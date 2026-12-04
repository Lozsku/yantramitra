"""Offline tests: maintenance API, confirm gate, retrieval, and the WebSocket loop with a fake Gemini Live session."""
import asyncio
import json
import os
import tempfile

import httpx
import pytest
from fastapi.testclient import TestClient

os.environ["STORE"] = "sqlite"
os.environ["SQLITE_PATH"] = tempfile.mktemp(suffix=".db")
os.environ["GOOGLE_CLOUD_PROJECT"] = ""  # keyword retrieval only, no network

from app import config, knowledge, live, plant, tools  # noqa: E402
from app.main import app  # noqa: E402
from app.store import reset_store_for_tests  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    reset_store_for_tests(tempfile.mktemp(suffix=".db"))
    from app import cmms
    cmms.seed_if_empty()
    client = TestClient(app)

    # Route the ToolBox's HTTP calls to the in-process app instead of a network socket.
    transport = httpx.ASGITransport(app=app)
    real = httpx.AsyncClient

    def fake_client(*a, **kw):
        kw.pop("transport", None)
        return real(*a, transport=transport, base_url="http://test", **kw)

    monkeypatch.setattr(tools.httpx, "AsyncClient", fake_client)
    monkeypatch.setattr(config, "CMMS_BASE_URL", "http://test/api/cmms")
    yield client


def test_asset_lookup_and_readings():
    a = plant.find_asset("kiln 2 id fan lo vibration")
    assert a and a["id"] == "KL2-IDF-01"
    assert plant.find_asset("Ramul Bhaag House fan")["id"] == "RM2-BHF-01"
    assert plant.find_asset("Ramillies Vyak House plan")["id"] == "RM2-BHF-01"
    assert plant.find_asset("coal mill lube pump")["id"] == "CM2-PMP-02"
    assert plant.find_asset("banana tree") is None
    r = plant.readings("KL2-IDF-01")
    assert r["values"]["vibration_mm_s"] > 4.5
    assert any(al["tag"] == "vibration_mm_s" for al in r["active_alarms"])


def test_knowledge_finds_troubleshooting_and_history():
    hits = knowledge.search("fan high vibration bearing temperature what to do", "KL2-IDF-01", use_embeddings=False)
    ids = [h["source"] for h in hits]
    assert "MAN-IDF-01 §6.3" in ids
    assert any(h["source"].startswith("WO-") or h["source"].startswith("SHIFT") or h["source"].startswith("MAN") for h in hits)


def test_maintenance_api_requires_key(fresh_store):
    r = fresh_store.post("/api/cmms/work-orders", json={"asset_id": "KL2-IDF-01", "problem": "x", "action": "y"})
    assert r.status_code == 401


def test_confirm_gate_blocks_same_turn_then_creates_and_verifies(fresh_store):
    async def flow():
        tb = tools.ToolBox()
        tb.note_user_turn()
        p = await tb.run("propose_work_order", {"asset": "kiln 2 id fan", "problem": "vibration 7 mm/s, DE bearing 78 C rising",
                                                "action": "replace DE bearing", "priority": "P1", "spare_part": "22220 E", "spare_qty": 1, "language": "te"})
        assert p["status"] == "DRAFT_NOT_CREATED"
        blocked = await tb.run("confirm_action", {"draft_id": p["draft_id"]})
        assert "BLOCKED" in blocked["error"]
        tb.note_user_turn()  # technician says "avunu"
        done = await tb.run("confirm_action", {"draft_id": p["draft_id"]})
        assert done["status"] == "DONE" and done["verified"] is True
        assert done["record"]["reserved"]["part_no"] == "22220 E"
        return done["record"]["id"]

    wo_id = asyncio.run(flow())
    wo = fresh_store.get(f"/api/cmms/work-orders/{wo_id}").json()
    assert wo["status"] == "OPEN" and wo["language"] == "te"
    sp = fresh_store.get("/api/cmms/spares/22220 E").json()
    assert sp["reserved"] == 1


def test_permit_needs_human_approval(fresh_store):
    async def flow():
        tb = tools.ToolBox()
        tb.note_user_turn()
        p = await tb.run("propose_permit", {"asset": "KL2-IDF-01", "work": "bearing replacement"})
        tb.note_user_turn()
        return await tb.run("confirm_action", {"draft_id": p["draft_id"]})

    r = asyncio.run(flow())
    assert r["record"]["status"] == "PENDING_APPROVAL"
    ok = fresh_store.post(f"/api/cmms/permits/{r['record']['id']}/approve").json()
    assert ok["status"] == "APPROVED"


def test_out_of_stock_is_refused(fresh_store):
    async def flow():
        tb = tools.ToolBox()
        tb.note_user_turn()
        p = await tb.run("propose_work_order", {"asset": "lube oil pump", "problem": "low pressure", "action": "replace strainer",
                                                "spare_part": "STR-40", "spare_qty": 1})
        tb.note_user_turn()
        return await tb.run("confirm_action", {"draft_id": p["draft_id"]})

    r = asyncio.run(flow())
    assert "409" in r["error"]


# ---------- WebSocket loop with a fake Gemini Live session ----------
from google.genai import types  # noqa: E402


class FakeSession:
    """Plays a scripted conversation: greeting, user speech, tool call, spoken answer, interruption."""

    def __init__(self):
        self.audio_in = 0
        self.tool_responses = []
        self.client_content = []
        self._q = asyncio.Queue()

    async def send_client_content(self, turns=None, turn_complete=True):
        self.client_content.append(turns)
        if len(self.client_content) == 1:
            await self._q.put(types.LiveServerMessage(server_content=types.LiveServerContent(
                model_turn=types.Content(parts=[types.Part(inline_data=types.Blob(data=b"\x00\x01" * 240, mime_type="audio/pcm"))]),
                output_transcription=types.Transcription(text="Namaste, which machine?"), turn_complete=True)))

    async def send_realtime_input(self, audio=None, audio_stream_end=None, **kw):
        self.audio_in += 1
        if self.audio_in == 3:
            await self._q.put(types.LiveServerMessage(server_content=types.LiveServerContent(
                input_transcription=types.Transcription(text="Kiln ID fan lo vibration ekkuva undi", language_code="te"))))
            await self._q.put(types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[
                types.FunctionCall(id="c1", name="get_asset_status", args={"asset": "kiln 2 id fan"})])))

    async def send_tool_response(self, function_responses=None):
        self.tool_responses.append(function_responses)
        await self._q.put(types.LiveServerMessage(server_content=types.LiveServerContent(
            model_turn=types.Content(parts=[types.Part(inline_data=types.Blob(data=b"\x00\x02" * 240, mime_type="audio/pcm"))]),
            output_transcription=types.Transcription(text="Vibration 6.8, limit 4.5."))))
        await self._q.put(types.LiveServerMessage(server_content=types.LiveServerContent(interrupted=True)))
        await self._q.put(types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True)))
        await self._q.put(None)

    async def receive(self):
        while True:
            m = await self._q.get()
            if m is None:
                await asyncio.sleep(3600)
            yield m
            if m.server_content and m.server_content.turn_complete:
                return


class FakeClient:
    def __init__(self):
        self.session = FakeSession()
        outer = self

        class _Live:
            def connect(self, model, config):
                class _Ctx:
                    async def __aenter__(self_inner):
                        return outer.session

                    async def __aexit__(self_inner, *a):
                        return False
                return _Ctx()

        class _Aio:
            live = _Live()

        self.aio = _Aio()


def test_websocket_voice_loop(fresh_store, monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(live, "make_client", lambda: fake)
    orig = live.run_session

    async def patched(ws, ip, client_factory=None):
        return await orig(ws, ip, client_factory=lambda: fake)

    monkeypatch.setattr("app.main.run_session", patched)
    events, audio = [], 0
    with fresh_store.websocket_connect("/ws") as ws:
        for _ in range(5):
            ws.send_bytes(b"\x00\x00" * 320)
        while True:
            m = ws.receive()
            if m.get("bytes"):
                audio += 1
                continue
            ev = json.loads(m["text"])
            events.append(ev["type"])
            if ev["type"] == "turn_complete" and "interrupted" in events:
                break
    assert "ready" in events and "tool_call" in events and "tool_result" in events and "interrupted" in events
    assert "latency" in events
    assert audio >= 2
    assert fake.session.tool_responses and fake.session.tool_responses[0][0].response["asset_id"] == "KL2-IDF-01"


def test_live_config_builds():
    cfg = live.build_config()
    names = [f.name for f in cfg.tools[0].function_declarations]
    assert "confirm_action" in names and cfg.input_audio_transcription is not None


class DropSession:
    """First connection answers one typed turn, then dies like a Gemini 1006 close."""

    def __init__(self, drop):
        self.drop = drop
        self.client_content = []
        self._q = asyncio.Queue()

    async def send_client_content(self, turns=None, turn_complete=True):
        self.client_content.append(turns.parts[0].text)
        if not turn_complete:
            return
        await self._q.put(types.LiveServerMessage(server_content=types.LiveServerContent(
            output_transcription=types.Transcription(text="Reply %d." % len(self.client_content)), turn_complete=True)))

    async def send_realtime_input(self, **kw):
        pass

    async def receive(self):
        m = await self._q.get()
        yield m
        if self.drop and len(self.client_content) >= 2:
            raise EOFError("1006 None. abnormal closure [internal]")


def test_dropped_live_connection_resumes_with_context(fresh_store, monkeypatch):
    sessions = [DropSession(drop=True), DropSession(drop=False)]

    class Client:
        class aio:
            class live:
                @staticmethod
                def connect(model, config):
                    s = sessions.pop(0)
                    Client.used.append(s)

                    class _Ctx:
                        async def __aenter__(self_inner):
                            return s

                        async def __aexit__(self_inner, *a):
                            return False
                    return _Ctx()
        used = []

    orig = live.run_session

    async def patched(ws, ip, client_factory=None):
        return await orig(ws, ip, client_factory=lambda: Client)

    monkeypatch.setattr("app.main.run_session", patched)
    events = []
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "text", "text": "Kiln ID fan vibration high"}))
        while True:
            ev = json.loads(ws.receive()["text"])
            events.append(ev["type"])
            if ev["type"] == "resumed":
                break
        ws.send_text(json.dumps({"type": "text", "text": "Permit pampinchu"}))
        while True:
            ev = json.loads(ws.receive()["text"])
            events.append(ev["type"])
            if ev["type"] == "turn_complete":
                break
    assert "reconnecting" in events and "resumed" in events and "error" not in events
    second = Client.used[1]
    assert "Kiln ID fan vibration high" in second.client_content[0]
    assert second.client_content[1] == "Permit pampinchu"


class ScriptSession:
    """Answers every typed turn with a long spoken reply sent in several audio chunks."""

    def __init__(self):
        self.client_content = []
        self.realtime = []
        self._q = asyncio.Queue()

    async def send_client_content(self, turns=None, turn_complete=True):
        self.client_content.append(turns.parts[0].text)
        if not turn_complete:
            return
        for i in range(4):
            await self._q.put(types.LiveServerMessage(server_content=types.LiveServerContent(
                model_turn=types.Content(parts=[types.Part(inline_data=types.Blob(data=b"\x00\x01" * 24000, mime_type="audio/pcm"))]),
                output_transcription=types.Transcription(text=f"Part {i} of a long answer. "))))
        await self._q.put(types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True)))

    async def send_realtime_input(self, **kw):
        self.realtime.append(kw)

    async def send_tool_response(self, function_responses=None):
        pass

    async def receive(self):
        while True:
            m = await self._q.get()
            yield m
            if m.server_content and m.server_content.turn_complete:
                return


def _client_for(sessions):
    class Client:
        used = []

        class aio:
            class live:
                @staticmethod
                def connect(model, config):
                    s = sessions.pop(0)
                    Client.used.append((s, config))

                    class _Ctx:
                        async def __aenter__(self_inner):
                            return s

                        async def __aexit__(self_inner, *a):
                            return False
                    return _Ctx()
    return Client


def _patch(monkeypatch, client):
    orig = live.run_session

    async def patched(ws, ip, client_factory=None):
        return await orig(ws, ip, client_factory=lambda: client)
    monkeypatch.setattr("app.main.run_session", patched)


def _until(ws, kind):
    seen = []
    while True:
        m = ws.receive()
        if m.get("bytes"):
            seen.append("audio")
            continue
        ev = json.loads(m["text"])
        seen.append(ev["type"])
        if ev["type"] == kind:
            return ev, seen


def test_memory_survives_a_new_session(fresh_store, monkeypatch):
    client = _client_for([ScriptSession(), ScriptSession()])
    _patch(monkeypatch, client)
    hello = json.dumps({"type": "hello", "device": "test-device-123", "mode": "vad"})
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(hello)
        _until(ws, "turn_complete")  # greeting
        ws.send_text(json.dumps({"type": "text", "text": "Kiln ID fan vibration high"}))
        _until(ws, "turn_complete")
    # mic switched off, session closed; a new session on the same browser remembers
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(hello)
        ready, _ = _until(ws, "ready")
        assert ready["remembered"] is True
        hist, _ = _until(ws, "history")
        assert any("Kiln ID fan vibration high" in t for _, t in hist["lines"])
    opener = client.used[1][0].client_content[0]
    assert "spoke with you" in opener and "Kiln ID fan vibration high" in opener
    # "New conversation" clears it
    fresh_store.post("/api/memory/forget", json={"device": "test-device-123"})
    from app import memory
    assert not memory.has_context(memory.load("d:test-device-123"))


def test_barge_in_tells_gemini_what_was_heard(fresh_store, monkeypatch):
    s = ScriptSession()
    client = _client_for([s])
    _patch(monkeypatch, client)
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "device": "test-device-456"}))
        _until(ws, "turn_complete")
        ws.send_text(json.dumps({"type": "text", "text": "What is wrong with the fan?"}))
        _until(ws, "turn_complete")
        # 4 chunks of 1 s were sent; the technician heard 1 s and cut in
        ws.send_text(json.dumps({"type": "barge_in", "heard_s": 1.0, "total_s": 4.0}))
        ws.send_text(json.dumps({"type": "text", "text": "Just the temperature"}))
        _until(ws, "turn_complete")
    note = [c for c in s.client_content if "interrupted your last answer" in c]
    assert note, s.client_content
    assert "Part 0" in note[0] and "Part 3" not in note[0]


def test_push_to_talk_config_and_signals(fresh_store, monkeypatch):
    cfg = live.build_config("ptt")
    assert cfg.realtime_input_config.automatic_activity_detection.disabled is True
    s = ScriptSession()
    client = _client_for([s])
    _patch(monkeypatch, client)
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "device": "test-device-789", "mode": "ptt"}))
        _until(ws, "turn_complete")
        ws.send_text(json.dumps({"type": "ptt", "on": True}))
        ws.send_bytes(b"\x00\x00" * 320)
        ws.send_text(json.dumps({"type": "ptt", "on": False}))
        ws.send_text(json.dumps({"type": "text", "text": "ok"}))
        _until(ws, "turn_complete")
    keys = [list(k.keys())[0] for k in s.realtime]
    assert keys[:3] == ["activity_start", "audio", "activity_end"]
    assert client.used[0][1].realtime_input_config.automatic_activity_detection.disabled is True


def test_speech_hints_in_config():
    cfg = live.build_config("vad", asr_hints=True)
    assert "te-IN" in cfg.input_audio_transcription.language_codes
    assert "22220 E" in cfg.input_audio_transcription.custom_vocabulary
    assert "RM2-BHF-01" in cfg.system_instruction.parts[0].text


def test_sign_in_needs_a_valid_google_token(monkeypatch):
    from app import auth
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "x.apps.googleusercontent.com")
    assert auth.verify("not-a-token") is None
    monkeypatch.setattr(config, "GOOGLE_CLIENT_ID", "")
    assert auth.verify("anything") is None


def test_typed_first_question_is_answered_not_greeted(fresh_store, monkeypatch):
    s1, s2 = ScriptSession(), ScriptSession()
    client = _client_for([s1, s2])
    _patch(monkeypatch, client)
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "device": "test-device-typed", "greet": False}))
        _until(ws, "ready")
        ws.send_text(json.dumps({"type": "text", "text": "Coal mill pump pressure low"}))
        _until(ws, "turn_complete")
    assert s1.client_content == ["Coal mill pump pressure low"]  # no greeting turn first
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "device": "test-device-typed", "greet": False}))
        _until(ws, "ready")
        ws.send_text(json.dumps({"type": "text", "text": "And the oil temperature?"}))
        _until(ws, "turn_complete")
    assert "Do not greet" in s2.client_content[0] and "Coal mill pump pressure low" in s2.client_content[0]
    assert s2.client_content[1] == "And the oil temperature?"


def test_muting_the_mic_ends_the_audio_stream_but_keeps_the_conversation(fresh_store, monkeypatch):
    class Refusing(ScriptSession):
        async def send_realtime_input(self, **kw):
            self.realtime.append(kw)
            if kw.get("audio_stream_end"):
                raise RuntimeError("1007 audio_stream_end not supported")

    s = Refusing()
    _patch(monkeypatch, _client_for([s]))
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "hello", "device": "test-device-mute", "greet": False}))
        _until(ws, "ready")
        ws.send_bytes(b"\x00\x00" * 320)
        ws.send_text(json.dumps({"type": "audio_end"}))  # the technician taps the mic off
        ws.send_text(json.dumps({"type": "text", "text": "Still there?"}))
        _, seen = _until(ws, "turn_complete")
    assert "error" not in seen  # a refused hint must not end the session
    assert [list(k.keys())[0] for k in s.realtime] == ["audio", "audio_stream_end"]
    assert s.client_content == ["Still there?"]
