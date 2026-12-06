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
    pump = plant.readings("CM2-PMP-02")
    assert set(pump["values"]) == {"pressure_bar", "oil_temp_c", "filter_dp_bar"}
    assert 0.3 < pump["values"]["filter_dp_bar"] < 0.8 and not pump["active_alarms"]


def test_knowledge_finds_troubleshooting_and_history():
    hits = knowledge.local_search("fan high vibration bearing temperature troubleshooting", "KL2-IDF-01", use_embeddings=False)
    ids = [h["source"] for h in hits]
    assert "MAN-IDF-01 §6.3" in ids, ids
    hits = knowledge.local_search("bearing replacement 22220 E", "KL2-IDF-01", use_embeddings=False)
    assert hits[0]["source"] == "MAN-IDF-01 §7.2"
    stock = knowledge.local_search("STR-40 strainer element stock purchase", use_embeddings=False)
    assert any(h["source"].startswith("WIKI-SPARES-01") for h in stock)


def test_knowledge_says_nothing_rather_than_something_irrelevant():
    assert knowledge.local_search("cricket score today", use_embeddings=False) == []
    found = asyncio.run(tools.ToolBox().run("search_knowledge", {"query": "who won the cricket match"}))
    assert found["results"] == [] and "Nothing relevant" in found["note"]


def test_corpus_covers_every_source_type():
    types = {c["type"] for c in knowledge.CHUNKS}
    assert {"manual", "sop", "wiki", "chat", "ticket"} <= types
    langs = {c["lang"] for c in knowledge.CHUNKS}
    assert {"en", "te", "hi"} <= langs
    assert "MAN-IDF-01 §6.3" in {c["source"] for c in knowledge.CHUNKS}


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


def test_record_carries_the_evidence_it_was_based_on(fresh_store):
    async def flow():
        tb = tools.ToolBox()
        tb.conversation_id = "c0123456789ab"
        tb.note_user_turn()
        tb.note_user_text("Kiln ID fan DE bearing hot, greasing kab hua tha?")
        await tb.run("get_asset_status", {"asset": "kiln fan"})
        await tb.run("search_knowledge", {"query": "ID fan DE bearing temperature high greasing", "asset": "KL2-IDF-01"})
        await tb.run("get_work_order_history", {"asset": "KL2-IDF-01"})
        p = await tb.run("propose_work_order", {"asset": "KL2-IDF-01", "problem": "DE bearing hot", "action": "regrease DE bearing"})
        tb.note_user_turn()
        tb.note_user_text("haan, bana do")
        done = await tb.run("confirm_action", {"draft_id": p["draft_id"]})
        assert done["status"] == "DONE"
        att = done["record"]["evidence_attached"]
        assert "evidence" not in done["record"] and att["readings"] == 4 and att["sources"] >= 1 and att["past_work_orders"] >= 1
        return done["record"]["id"]

    wo = fresh_store.get(f"/api/cmms/work-orders/{asyncio.run(flow())}").json()
    ev = wo["evidence"]
    assert ev["readings"]["values"]["vibration_mm_s"] > 4.5 and any("vibration_mm_s HIGH" in a for a in ev["readings"]["alarms"])
    assert ev["sources"] and all(x["source"] and x["title"] for x in ev["sources"])
    assert ev["past_work_orders"][0].startswith("WO-") and ev["conversation_id"] == "c0123456789ab"
    assert wo["confirmation"] == "haan, bana do"


def test_permit_needs_human_approval(fresh_store, monkeypatch):
    async def flow():
        tb = tools.ToolBox()
        tb.note_user_turn()
        p = await tb.run("propose_permit", {"asset": "KL2-IDF-01", "work": "bearing replacement"})
        tb.note_user_turn()
        return await tb.run("confirm_action", {"draft_id": p["draft_id"]})

    r = asyncio.run(flow())
    assert r["record"]["status"] == "PENDING_APPROVAL" and r["verified"] is True
    url = f"/api/cmms/permits/{r['record']['id']}/approve"
    # Nobody configured as supervisor: nobody can approve, and the agent's own API key does not count.
    assert fresh_store.post(url).status_code == 401
    assert fresh_store.post(url, headers={"X-API-Key": config.CMMS_API_KEY}).status_code == 401
    monkeypatch.setattr(config, "SUPERVISOR_PIN", "4321")
    assert fresh_store.post(url, headers={"X-Supervisor-Pin": "0000"}).status_code == 401
    assert fresh_store.post(url, headers={"Authorization": "Bearer forged"}).status_code == 401
    ok = fresh_store.post(url, headers={"X-Supervisor-Pin": "4321"}).json()
    assert ok["status"] == "APPROVED" and ok["approved_by"] == "shift in-charge (PIN)"
    assert fresh_store.post(url, headers={"X-Supervisor-Pin": "4321"}).status_code == 409  # already approved


def test_confirm_needs_a_yes_not_just_any_reply(fresh_store):
    async def propose(tb):
        tb.note_user_turn()
        tb.note_user_text("Kiln fan bearing change ka work order bana do")
        return (await tb.run("propose_work_order", {"asset": "KL2-IDF-01", "problem": "DE bearing hot",
                                                    "action": "replace DE bearing", "priority": "P2"}))["draft_id"]

    async def flow():
        tb = tools.ToolBox()
        d = await propose(tb)
        tb.note_user_turn()
        tb.note_user_text("nahi, P1 chahiye")  # a change, not a yes
        no = await tb.run("confirm_action", {"draft_id": d})
        assert "did not agree" in no["error"]
        tb.note_user_turn()
        tb.note_user_text("hmm")  # neither; offline there is no classifier, so ask again
        unclear = await tb.run("confirm_action", {"draft_id": d})
        assert "no clear yes" in unclear["error"]
        tb.note_user_turn()
        tb.note_user_text("అవును, చేయండి")  # Telugu: yes, do it
        done = await tb.run("confirm_action", {"draft_id": d})
        assert done["status"] == "DONE" and done["record"]["confirmation"] == "అవును, చేయండి"

    asyncio.run(flow())


def test_consent_words():
    from app import consent
    for yes in ["haan kar do", "Yes.", "avunu", "sare", "हाँ", "ठीक है", "ஆமா", "होय", "ok go ahead"]:
        assert consent.quick(yes) == "yes", yes
    for no in ["no", "nahi", "vaddu", "ruko", "don't", "வேண்டாம்", "नको", "wait, change it to P1"]:
        assert consent.quick(no) == "no", no
    for unclear in ["haan but P1 karo... nahi", "the kiln fan", "ok, problem ledu", "haan, lekin P2 rakho", "సరే కానీ రేపు చేయి"]:
        assert consent.quick(unclear) == "unclear", unclear
    assert consent.quick("") == "none"


def test_history_comes_from_the_maintenance_system(fresh_store):
    async def flow():
        tb = tools.ToolBox()
        before = await tb.run("get_work_order_history", {"asset": "kiln 2 id fan"})
        assert {"WO-48213", "WO-46102"} <= {w["id"] for w in before["work_orders"]}
        tb.note_user_turn()
        d = (await tb.run("propose_work_order", {"asset": "KL2-IDF-01", "problem": "noise", "action": "inspect coupling"}))["draft_id"]
        tb.note_user_turn()
        tb.note_user_text("yes")
        done = await tb.run("confirm_action", {"draft_id": d})
        after = await tb.run("get_work_order_history", {"asset": "KL2-IDF-01"})
        assert after["work_orders"][0]["id"] == done["record"]["id"]  # newest first
        assert all(w["id"] != "WO-47730" for w in after["work_orders"])  # another machine's history

    asyncio.run(flow())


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
    assert "latency" in events and "focus" in events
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
        assert any("Kiln ID fan vibration high" in l[1] for l in hist["lines"])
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


def test_hedged_call_takes_the_faster_duplicate():
    from app.hedge import hedged
    calls = []

    async def call():
        calls.append(1)
        await asyncio.sleep(5 if len(calls) == 1 else 0.01)  # the first request hangs, the duplicate is quick
        return len(calls)

    async def run():
        t = asyncio.get_event_loop().time()
        r = await hedged(call, after=0.05)
        return r, asyncio.get_event_loop().time() - t

    r, took = asyncio.run(run())
    assert len(calls) == 2 and took < 1

    async def fast():
        return "ok"
    assert asyncio.run(hedged(fast, after=1)) == "ok"


def test_recent_field_report_about_the_machine_keeps_a_slot(monkeypatch):
    import time as _time
    monkeypatch.setattr(knowledge.time, "time", lambda: _time.mktime((2026, 12, 5, 12, 0, 0, 0, 0, -1)))
    q = "was the DE bearing greased"
    # Top 3 without a machine: manual, SOP, wiki and a 2025 work order outrank this week's chat.
    plain = [h["source"] for h in knowledge.local_search(q, k=3, use_embeddings=False)]
    assert "CHAT-MECH-L2-2026-11" not in plain, plain
    # Asked about the machine, this week's shift chat about it keeps a slot.
    hits = [h["source"] for h in knowledge.local_search(q, "KL2-IDF-01", k=3, use_embeddings=False)]
    assert "CHAT-MECH-L2-2026-11" in hits, hits
    # Months later the same chat is no longer "recent" and gets no special slot.
    monkeypatch.setattr(knowledge.time, "time", lambda: _time.mktime((2027, 6, 1, 12, 0, 0, 0, 0, -1)))
    later = [h["source"] for h in knowledge.local_search(q, "KL2-IDF-01", k=3, use_embeddings=False)]
    assert "CHAT-MECH-L2-2026-11" not in later, later


def test_new_conversation_keeps_the_old_one_to_read_or_continue(fresh_store, monkeypatch):
    client = _client_for([ScriptSession(), ScriptSession(), ScriptSession()])
    _patch(monkeypatch, client)
    who = {"device": "test-device-hist"}
    hello = json.dumps({"type": "hello", **who, "mode": "vad"})
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(hello)
        _until(ws, "turn_complete")
        ws.send_text(json.dumps({"type": "text", "text": "Cooler fan damper stuck"}))
        _until(ws, "turn_complete")
    # Shown on page load, before any session is opened
    h = fresh_store.post("/api/conversations", json=who).json()
    assert h["active"] and h["current"]["title"] == "Cooler fan damper stuck"
    first = h["active"]
    # New conversation: nothing active, but the old one is still listed
    fresh_store.post("/api/memory/forget", json=who)
    h = fresh_store.post("/api/conversations", json=who).json()
    assert h["active"] is None and [it["id"] for it in h["items"]] == [first]
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(hello)
        ready, _ = _until(ws, "ready")
        assert ready["remembered"] is False and ready["conversation"]["id"] != first
        _until(ws, "turn_complete")
        ws.send_text(json.dumps({"type": "text", "text": "Lube pump pressure low"}))
        _until(ws, "turn_complete")
    h = fresh_store.post("/api/conversations", json=who).json()
    assert len(h["items"]) == 2 and h["active"] != first
    # Another browser cannot read it
    assert fresh_store.post("/api/conversations/get", json={"device": "someone-else-1", "id": first}).status_code == 404
    # Continue the first one: the next session gets its transcript and context
    r = fresh_store.post("/api/conversations/resume", json=who | {"id": first}).json()
    assert any("Cooler fan damper stuck" in l[1] for l in r["lines"])
    with fresh_store.websocket_connect("/ws") as ws:
        ws.send_text(hello)
        hist, _ = _until(ws, "history")
        assert hist["id"] == first
    assert "Cooler fan damper stuck" in client.used[2][0].client_content[0]
    # Delete
    assert fresh_store.post("/api/conversations/delete", json=who | {"id": first}).json()["ok"]
    h = fresh_store.post("/api/conversations", json=who).json()
    assert first not in [it["id"] for it in h["items"]] and h["active"] is None


def test_memory_saved_before_history_is_kept():
    from app import memory
    from app.store import get_store
    get_store().put("memory", "d_old-browser-1", {"lines": [["user", "Kiln fan hot"], ["agent", "Checking."]],
                                                 "asset": None, "records": [], "drafts": {}, "updated": __import__("time").time()})
    mem = memory.load("d:old-browser-1")
    assert mem["lines"][0][:2] == ["user", "Kiln fan hot"]
    assert memory.history("d:old-browser-1")["items"][0]["title"] == "Kiln fan hot"


def test_focus_follows_the_machine_being_discussed():
    from app import memory
    mem = memory.empty()
    a = live.focus_of({"asset": "raw mill fan"}, {"query": "x", "results": []})
    assert a["id"] == "RM2-BHF-01"
    assert memory.note_focus(mem, a["id"], a["name"]) is None
    assert memory.note_focus(mem, a["id"], a["name"]) is False  # same machine: no new marker
    prev = memory.note_focus(mem, "KL2-IDF-01", "Kiln-2 ID fan")
    assert prev["id"] == "RM2-BHF-01" and mem["assets"] == ["RM2-BHF-01", "KL2-IDF-01"]
    assert [l[0] for l in mem["lines"]] == ["focus", "focus"]
    assert live.focus_of({"asset": "kiln fan"}, {"error": "x"}) is None


def test_reading_history_shows_what_one_reading_hides(fresh_store, monkeypatch):
    # Cooler fan 3: a moment between surges looks normal, the last 5 minutes do not.
    import math
    t = math.ceil((plant._T0 + 600) / plant.SURGE_EVERY_S) * plant.SURGE_EVERY_S + 60  # 60 s after a surge started
    monkeypatch.setattr(plant.time, "time", lambda: t)
    now = plant.readings("CL2-CF-03")
    assert now["values"]["motor_current_a"] < 540 and not now["active_alarms"]
    h = plant.history("CL2-CF-03", 5)
    cur = h["tags"]["motor_current_a"]
    assert cur["trend"] == "spiking" and len(cur["excursions"]) == 2 and cur["max"] > 540
    assert "past its alarm 540 2 times" in h["summary"]
    assert h["tags"]["de_bearing_temp_c"]["trend"] == "steady"
    assert len(h["t"]) == 151 and h["t"][-1] == 0 and h["step_s"] == 2 and max(h["series"]["motor_current_a"]) > 540
    # Kiln-2 ID fan: past its alarm the whole window
    k = plant.history("KL2-IDF-01", 5)
    assert k["tags"]["vibration_mm_s"]["past_alarm_whole_time"] and "the whole time" in k["summary"]
    # Page API (by name), and longer windows are sampled more coarsely
    r = fresh_store.get("/api/plant/cooler fan 3/history?minutes=30").json()
    assert r["asset_id"] == "CL2-CF-03" and r["step_s"] == 7 and len(r["series"]["motor_current_a"]) == 258
    assert len(r["tags"]["motor_current_a"]["excursions"]) == 6 and max(r["series"]["motor_current_a"]) > 540  # every surge counted and drawn

    async def flow():
        tb = tools.ToolBox()
        res = await tb.run("get_reading_history", {"asset": "cooler fan", "minutes": 5})
        assert res["asset_id"] == "CL2-CF-03" and len(res["coarse_series"]["motor_current_a"]) == 10
        assert "series" not in res and res["tags"]["motor_current_a"]["trend"] == "spiking"
        tb.note_user_turn()
        p = await tb.run("propose_work_order", {"asset": "CL2-CF-03", "problem": "current surges", "action": "check damper actuator"})
        assert "past its alarm 540" in tb.drafts[p["draft_id"]]["evidence"]["trend"]["summary"]
    asyncio.run(flow())
