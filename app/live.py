"""Bridge between a browser WebSocket and a Gemini Live API session.

Browser -> server: binary frames of 16 kHz mono PCM16, or JSON {"type": "text", "text": ...}
Server -> browser: binary frames of 24 kHz PCM16 audio, and JSON events:
  ready, input_transcript, output_transcript, tool_call, tool_result, interrupted,
  turn_complete, latency, usage, error, closed
"""
import asyncio
import json
import logging
import time

from fastapi import WebSocket
from google import genai
from google.genai import types

from . import config, guard
from .prompts import GREETING, SYSTEM_PROMPT
from .tools import DECLARATIONS, ToolBox

log = logging.getLogger("live")


def build_config() -> types.LiveConnectConfig:
    decls = []
    for d in DECLARATIONS:
        fd = types.FunctionDeclaration(name=d["name"], description=d["description"], parameters=d["parameters"])
        try:  # Gemini 3.8 Live defaults to non-blocking calls; our tools are quick, so block for simpler turn-taking.
            fd.behavior = types.Behavior.BLOCKING
        except Exception:
            pass
        decls.append(fd)
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=types.Content(parts=[types.Part(text=SYSTEM_PROMPT)]),
        tools=[types.Tool(function_declarations=decls)],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=config.VOICE))),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                # Plant noise: be slow to decide speech started, quick to notice it ended.
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                prefix_padding_ms=200,
                silence_duration_ms=500,
            )),
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
    )


def make_client() -> genai.Client:
    return genai.Client(vertexai=True, project=config.PROJECT, location=config.LIVE_LOCATION)


class Turn:
    def __init__(self):
        self.user_speaking = False
        self.user_end_t = None
        self.first_audio_sent = False


async def run_session(ws: WebSocket, client_ip: str, client_factory=make_client):
    ok, reason = guard.try_start(client_ip)
    if not ok:
        await ws.send_json({"type": "error", "message": reason})
        await ws.close()
        return
    started = time.time()
    tb = ToolBox()
    turn = Turn()

    async def send_event(ev: dict):
        try:
            await ws.send_text(json.dumps(ev, default=str))
        except Exception:
            pass

    def user_activity():
        if not turn.user_speaking:
            turn.user_speaking = True
            tb.note_user_turn()
        turn.user_end_t = time.perf_counter()

    try:
        client = client_factory()
        async with client.aio.live.connect(model=config.LIVE_MODEL, config=build_config()) as session:
            await send_event({"type": "ready", "model": config.LIVE_MODEL, "max_seconds": config.MAX_SESSION_SECONDS})
            await session.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=GREETING)]),
                                              turn_complete=True)

            async def upstream():
                while True:
                    msg = await ws.receive()
                    if msg.get("type") == "websocket.disconnect":
                        return
                    if msg.get("bytes"):
                        await session.send_realtime_input(audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
                    elif msg.get("text"):
                        data = json.loads(msg["text"])
                        if data.get("type") == "text" and data.get("text"):
                            user_activity()
                            turn.user_speaking = False
                            await send_event({"type": "input_transcript", "text": data["text"], "typed": True})
                            await session.send_client_content(
                                turns=types.Content(role="user", parts=[types.Part(text=data["text"])]), turn_complete=True)
                        elif data.get("type") == "audio_end":
                            await session.send_realtime_input(audio_stream_end=True)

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
                                await send_event({"type": "input_transcript", "text": sc.input_transcription.text,
                                                  "lang": sc.input_transcription.language_code})
                            if sc.model_turn:
                                for p in sc.model_turn.parts or []:
                                    if p.inline_data and p.inline_data.data:
                                        if not turn.first_audio_sent:
                                            turn.first_audio_sent = True
                                            if turn.user_end_t:
                                                await send_event({"type": "latency", "ms": round((time.perf_counter() - turn.user_end_t) * 1000),
                                                                  "measure": "end of user speech to first agent audio (server)"})
                                            turn.user_speaking = False
                                        await ws.send_bytes(p.inline_data.data)
                            if sc.output_transcription and sc.output_transcription.text:
                                await send_event({"type": "output_transcript", "text": sc.output_transcription.text})
                            if sc.interrupted:
                                await send_event({"type": "interrupted"})
                                turn.first_audio_sent = False
                            if sc.turn_complete:
                                await send_event({"type": "turn_complete"})
                                turn.first_audio_sent = False
                                turn.user_speaking = False
                        if m.tool_call and m.tool_call.function_calls:
                            responses = []
                            for fc in m.tool_call.function_calls:
                                await send_event({"type": "tool_call", "name": fc.name, "args": fc.args})
                                result = await tb.run(fc.name, dict(fc.args or {}))
                                await send_event({"type": "tool_result", "name": fc.name, "result": result})
                                responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
                            await session.send_tool_response(function_responses=responses)
                        if m.usage_metadata and m.usage_metadata.total_token_count:
                            await send_event({"type": "usage", "total_tokens": m.usage_metadata.total_token_count})
                        if m.go_away:
                            await send_event({"type": "error", "message": "Session is ending soon, please reconnect."})

            tasks = [asyncio.create_task(upstream()), asyncio.create_task(downstream())]
            done, pending = await asyncio.wait(tasks, timeout=config.MAX_SESSION_SECONDS, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception():
                    raise t.exception()
            if not done:
                await send_event({"type": "error", "message": "Demo sessions are limited to 5 minutes. Press Start to talk again."})
    except Exception as e:
        log.exception("live session failed")
        await send_event({"type": "error", "message": f"Voice session error: {e}"})
    finally:
        guard.finish(time.time() - started)
        await send_event({"type": "closed", "tool_log": tb.log})
        try:
            await ws.close()
        except Exception:
            pass
