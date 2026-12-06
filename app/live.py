"""Bridge between a browser WebSocket and a Gemini Live API session.

Browser -> server:
  first message (optional) {"type": "hello", "device": "<uuid>", "id_token": "<Google ID token>", "mode": "vad"|"ptt"}
  binary frames of 16 kHz mono PCM16
  {"type": "text", "text": ...}                       typed question
  {"type": "ptt", "on": true|false}                   push-to-talk press / release (mode "ptt")
  {"type": "barge_in", "heard_s": x, "total_s": y}    the browser cut the agent's audio because the technician spoke
Server -> browser: binary frames of 24 kHz PCM16 audio, and JSON events:
  ready, history, input_transcript, output_transcript, tool_call, tool_result, focus, interrupted,
  turn_complete, latency, usage, reconnecting, resumed, error, closed
"""
import asyncio
import json
import logging
import time

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from . import auth, config, guard, memory, plant
from .prompts import GREETING, SYSTEM_PROMPT, VOCABULARY, vocabulary_note
from .tools import DECLARATIONS, ToolBox

log = logging.getLogger("live")


def build_config(mode: str = "vad", asr_hints: bool = None) -> types.LiveConnectConfig:
    asr_hints = config.LIVE_ASR_HINTS if asr_hints is None else asr_hints
    decls = []
    for d in DECLARATIONS:
        fd = types.FunctionDeclaration(name=d["name"], description=d["description"], parameters=d["parameters"])
        try:  # Gemini 3.8 Live defaults to non-blocking calls; our tools are quick, so block for simpler turn-taking.
            fd.behavior = types.Behavior.BLOCKING
        except Exception:
            pass
        decls.append(fd)
    if mode == "ptt":
        # Loud areas: the technician holds the button while speaking, so noise never starts or ends a turn.
        vad = types.AutomaticActivityDetection(disabled=True)
    else:
        vad = types.AutomaticActivityDetection(
            # Plant noise: be slow to decide speech started, quick to notice it ended.
            start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
            end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
            prefix_padding_ms=200,
            silence_duration_ms=500,
        )
    transcription = types.AudioTranscriptionConfig()
    if asr_hints:
        # Tell the recogniser which languages to expect and bias it toward plant words.
        transcription = types.AudioTranscriptionConfig(language_codes=config.ASR_LANGUAGES, custom_vocabulary=VOCABULARY)
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=types.Content(parts=[types.Part(text=SYSTEM_PROMPT + vocabulary_note())]),
        tools=[types.Tool(function_declarations=decls)],
        input_audio_transcription=transcription,
        output_audio_transcription=types.AudioTranscriptionConfig(),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=config.VOICE))),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=vad,
            activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS),
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
    )


def focus_of(args: dict, result: dict):
    """The machine a tool call was about, if any (from its result, else from the asset it was asked for)."""
    if not isinstance(result, dict) or result.get("error"):
        return None
    aid = result.get("asset_id") or (result.get("record") or {}).get("asset_id")
    if not aid and (args or {}).get("asset"):
        a = plant.find_asset(str(args["asset"]))
        aid = a and a["id"]
    return plant.assets().get(aid) if aid else None


def make_client() -> genai.Client:
    return genai.Client(vertexai=True, project=config.PROJECT, location=config.LIVE_LOCATION)


class Turn:
    """State of the agent's current spoken answer, for latency and interruption handling."""

    def __init__(self):
        self.user_speaking = False
        self.user_end_t = None
        self.first_audio_sent = False
        self.generating = False      # Gemini is still sending audio for this answer
        self.audio_s = 0.0           # seconds of answer audio sent to the browser
        self.text = ""               # transcript of the answer so far
        self.suppress = False        # drop the rest of an answer the technician cut off
        self.cut_noted = False
        self.last_text, self.last_audio_s = "", 0.0

    def new_answer(self):
        if self.text:
            self.last_text, self.last_audio_s = self.text, self.audio_s
        self.first_audio_sent = False
        self.generating = False
        self.audio_s = 0.0
        self.text = ""
        self.cut_noted = False


def _retryable(e: Exception) -> bool:
    txt = f"{type(e).__name__} {e}"
    return any(k in txt for k in ("1006", "1011", "ConnectionClosed", "EOFError", "unexpected end", "internal", "UNAVAILABLE", "503"))


def _config_rejected(e: Exception) -> bool:
    txt = f"{e}".lower()
    return any(k in txt for k in ("invalid argument", "invalid_argument", "unknown name", "not supported", "1007", "400"))


async def _hello(ws: WebSocket, timeout: float = 1.5):
    """Read the optional hello. Returns (hello_dict, first_other_message_or_None)."""
    try:
        msg = await asyncio.wait_for(ws.receive(), timeout=timeout)
    except asyncio.TimeoutError:
        return {}, None
    if msg.get("text"):
        try:
            data = json.loads(msg["text"])
            if data.get("type") == "hello":
                return data, None
        except Exception:
            pass
    return {}, msg


async def run_session(ws: WebSocket, client_ip: str, client_factory=make_client):
    ok, reason = guard.try_start(client_ip)
    if not ok:
        await ws.send_json({"type": "error", "message": reason})
        await ws.close()
        return
    started = time.time()
    hello, early_msg = await _hello(ws)
    user = auth.verify(hello.get("id_token", ""))
    uid = user["uid"] if user else ("d:" + str(hello.get("device", ""))[:80])
    if not memory.valid_uid(uid):
        uid = ""
    mode = "ptt" if hello.get("mode") == "ptt" else "vad"
    mem = memory.load(uid)
    tb = ToolBox(user_name=user["name"] if user else "", drafts=mem["drafts"])
    tb.conversation_id = mem["id"]
    turn = Turn()

    async def send_event(ev: dict):
        try:
            await ws.send_text(json.dumps(ev, default=str))
        except Exception:
            pass

    def remember():
        mem["drafts"] = {k: {kk: vv for kk, vv in v.items() if kk != "turn"} for k, v in tb.drafts.items()}
        memory.save(uid, mem)

    def user_activity():
        if not turn.user_speaking:
            turn.user_speaking = True
            tb.note_user_turn()
        turn.user_end_t = time.perf_counter()

    asr_hints = None
    try:
        client = client_factory()
        attempt = 0
        while True:
            remaining = config.MAX_SESSION_SECONDS - (time.time() - started)
            if remaining <= 5:
                await send_event({"type": "error", "message": "Demo sessions are limited to 5 minutes. Tap the mic to continue; I will remember where we were."})
                break
            try:
                async with client.aio.live.connect(model=config.LIVE_MODEL, config=build_config(mode, asr_hints)) as session:
                    if attempt == 0:
                        await send_event({"type": "ready", "model": config.LIVE_MODEL, "max_seconds": config.MAX_SESSION_SECONDS,
                                          "mode": mode, "user": user and {"name": user["name"], "picture": user["picture"]},
                                          "remembered": memory.has_context(mem),
                                          "conversation": {"id": mem["id"], "title": mem.get("title", "")}})
                        # A session opened by a typed question must answer that question, not greet first.
                        greet = hello.get("greet", True) is not False
                        if memory.has_context(mem):
                            await send_event({"type": "history", "id": mem["id"], "title": mem.get("title", ""),
                                              "lines": mem["lines"][-120:], "records": mem["records"],
                                              "asset": mem["asset"], "assets": mem["assets"]})
                            opener = memory.context_prompt(mem, "welcome_back" if greet else "context")
                        else:
                            opener = GREETING if greet else None
                        if opener:
                            await session.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=opener)]),
                                                              turn_complete=greet)
                    else:
                        # Upstream dropped: carry the conversation and open drafts into the new session.
                        await session.send_client_content(
                            turns=types.Content(role="user", parts=[types.Part(text=memory.context_prompt(mem, "reconnect"))]),
                            turn_complete=False)
                        await send_event({"type": "resumed"})

                    async def note_cut(heard_s: float):
                        """Tell Gemini what the technician actually heard before cutting it off."""
                        text, total = (turn.text, turn.audio_s) if turn.text else (turn.last_text, turn.last_audio_s)
                        if turn.cut_noted or not text:
                            return
                        turn.cut_noted = True
                        turn.last_text = ""
                        frac = max(0.0, min(1.0, heard_s / total)) if total else 0.0
                        heard = text[: int(len(text) * frac)].strip()
                        if mem["lines"] and mem["lines"][-1][0] == "agent":
                            mem["lines"][-1][1] = heard + " [cut off]"
                        note = ("[System note, not spoken by the technician] The technician interrupted your last answer. "
                                f"They heard only: \"{heard}\". The rest was not heard; do not continue or repeat it. "
                                "Listen to what they say now and answer only that, in one or two short sentences.")
                        await session.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=note)]),
                                                          turn_complete=False)

                    async def handle(msg):
                        if msg.get("type") == "websocket.disconnect":
                            return False
                        if msg.get("bytes"):
                            await session.send_realtime_input(audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
                            return True
                        if not msg.get("text"):
                            return True
                        data = json.loads(msg["text"])
                        kind = data.get("type")
                        if kind == "text" and data.get("text"):
                            user_activity()
                            tb.note_user_text(data["text"])
                            turn.user_speaking = False
                            if turn.generating:
                                turn.suppress = True
                            await send_event({"type": "input_transcript", "text": data["text"], "typed": True})
                            memory.add_line(mem, "user", data["text"])
                            await session.send_client_content(
                                turns=types.Content(role="user", parts=[types.Part(text=data["text"])]), turn_complete=True)
                        elif kind == "ptt":
                            if data.get("on"):
                                user_activity()
                                if turn.generating:
                                    turn.suppress = True
                                await session.send_realtime_input(activity_start=types.ActivityStart())
                            else:
                                turn.user_end_t = time.perf_counter()
                                await session.send_realtime_input(activity_end=types.ActivityEnd())
                        elif kind == "barge_in":
                            if turn.generating:
                                turn.suppress = True
                            await note_cut(float(data.get("heard_s") or 0))
                        elif kind == "audio_end" and mode == "vad":
                            # The technician muted the mic: let Gemini close the turn instead of waiting for silence.
                            # Only a hint, so a refusal must not end the conversation.
                            try:
                                await session.send_realtime_input(audio_stream_end=True)
                            except Exception as e:
                                log.warning("audio_stream_end not accepted: %s", e)
                        return True

                    async def upstream():
                        if early_msg is not None and attempt == 0:
                            if not await handle(early_msg):
                                return
                        while True:
                            if not await handle(await ws.receive()):
                                return

                    async def downstream():
                        while True:
                            async for m in session.receive():
                                if m.voice_activity and m.voice_activity.voice_activity_type:
                                    t = str(m.voice_activity.voice_activity_type)
                                    if t.endswith("ACTIVITY_START"):
                                        user_activity()
                                    elif t.endswith("ACTIVITY_END"):
                                        turn.user_end_t = time.perf_counter()
                                sc = m.server_content
                                if sc:
                                    if sc.input_transcription and sc.input_transcription.text:
                                        user_activity()
                                        tb.note_user_text(sc.input_transcription.text)
                                        memory.add_line(mem, "user", sc.input_transcription.text)
                                        await send_event({"type": "input_transcript", "text": sc.input_transcription.text,
                                                          "lang": sc.input_transcription.language_code})
                                    if sc.model_turn:
                                        for p in sc.model_turn.parts or []:
                                            if p.inline_data and p.inline_data.data:
                                                if turn.suppress:
                                                    continue
                                                turn.generating = True
                                                if not turn.first_audio_sent:
                                                    turn.first_audio_sent = True
                                                    if turn.user_end_t:
                                                        await send_event({"type": "latency", "ms": round((time.perf_counter() - turn.user_end_t) * 1000),
                                                                          "measure": "end of user speech to first agent audio (server)"})
                                                    turn.user_speaking = False
                                                turn.audio_s += len(p.inline_data.data) / 48000  # 24 kHz, 16-bit mono
                                                await ws.send_bytes(p.inline_data.data)
                                    if sc.output_transcription and sc.output_transcription.text and not turn.suppress:
                                        turn.text += sc.output_transcription.text
                                        memory.add_line(mem, "agent", sc.output_transcription.text)
                                        await send_event({"type": "output_transcript", "text": sc.output_transcription.text})
                                    if sc.interrupted:
                                        await send_event({"type": "interrupted"})
                                        turn.suppress = False
                                        turn.new_answer()
                                    if sc.turn_complete:
                                        if not turn.suppress:
                                            await send_event({"type": "turn_complete"})
                                        turn.suppress = False
                                        turn.new_answer()
                                        turn.user_speaking = False
                                        remember()
                                if m.tool_call and m.tool_call.function_calls:
                                    responses = []
                                    for fc in m.tool_call.function_calls:
                                        await send_event({"type": "tool_call", "name": fc.name, "args": fc.args})
                                        result = await tb.run(fc.name, dict(fc.args or {}))
                                        await send_event({"type": "tool_result", "name": fc.name, "result": result})
                                        memory.note_tool(mem, fc.name, result)
                                        a = focus_of(dict(fc.args or {}), result)
                                        if a:
                                            prev = memory.note_focus(mem, a["id"], a["name"])
                                            if prev is not False:
                                                await send_event({"type": "focus", "via": fc.name, "previous": prev,
                                                                  "asset": {"id": a["id"], "name": a["name"], "area": a.get("area")}})
                                        responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
                                    await session.send_tool_response(function_responses=responses)
                                    remember()
                                if m.usage_metadata and m.usage_metadata.total_token_count:
                                    await send_event({"type": "usage", "total_tokens": m.usage_metadata.total_token_count})
                                if m.go_away:
                                    await send_event({"type": "error", "message": "Session is ending soon, please reconnect."})

                    tasks = [asyncio.create_task(upstream()), asyncio.create_task(downstream())]
                    done, pending = await asyncio.wait(tasks, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
                    for t in pending:
                        t.cancel()
                    errors = [t.exception() for t in done if t.exception()]
                    if errors:
                        raise errors[0]
                    if not done:
                        await send_event({"type": "error", "message": "Demo sessions are limited to 5 minutes. Tap the mic to continue; I will remember where we were."})
                    break
            except (WebSocketDisconnect, asyncio.CancelledError):
                raise
            except Exception as e:
                if attempt == 0 and asr_hints is not False and config.LIVE_ASR_HINTS and _config_rejected(e):
                    log.warning("speech hints rejected by the model (%s); continuing without them", e)
                    asr_hints = False
                    continue
                if attempt >= config.LIVE_RECONNECTS or not _retryable(e):
                    raise
                attempt += 1
                log.warning("live upstream dropped (%s), reconnecting %d", e, attempt)
                await send_event({"type": "reconnecting", "message": "Connection to Gemini dropped, reconnecting with context…"})
                await asyncio.sleep(0.5)
    except Exception as e:
        log.exception("live session failed")
        await send_event({"type": "error", "message": f"Voice session error: {e}"})
    finally:
        remember()
        guard.finish(time.time() - started)
        await send_event({"type": "closed", "tool_log": tb.log})
        try:
            await ws.close()
        except Exception:
            pass
