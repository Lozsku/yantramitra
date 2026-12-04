"""Stream each noisy clip into a real Gemini Live session (same config and tools as the app) and measure:
  - tool accuracy: did the agent call an expected tool for the right machine / part?
  - latency: end of speech -> first agent audio
  - interruption handling: does a second utterance during the agent's answer interrupt it and get handled?

Run in Cloud Shell after deploy:
  pip install -r requirements.txt
  CMMS_BASE_URL=https://<service>/api/cmms GOOGLE_CLOUD_PROJECT=<project> python -m eval.run_eval
"""
import asyncio
import json
import os
import statistics
import sys
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from google.genai import types  # noqa: E402

from app import config, live, plant  # noqa: E402
from app.tools import ToolBox  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
AUDIO = os.path.join(HERE, "audio")
OUTDIR = os.path.join(HERE, "out")
CHUNK = 640 * 2  # 40 ms of 16 kHz PCM16


def load(name):
    with wave.open(os.path.join(AUDIO, name)) as w:
        return w.readframes(w.getnframes())


def judge(spec, calls):
    names = [c["name"] for c in calls]
    hit_tool = any(n in spec["expect_tools"] for n in names)
    ok_target = True
    if spec.get("expect_asset"):
        ok_target = False
        for c in calls:
            a = plant.find_asset(str(c["args"].get("asset", "")))
            if a and a["id"] == spec["expect_asset"]:
                ok_target = True
    if spec.get("expect_part"):
        ok_target = any(spec["expect_part"] in str(c["args"].get("part_no", "")) for c in calls)
    return hit_tool and ok_target


async def stream(session, pcm, realtime=True):
    for i in range(0, len(pcm), CHUNK):
        await session.send_realtime_input(audio=types.Blob(data=pcm[i:i + CHUNK], mime_type="audio/pcm;rate=16000"))
        if realtime:
            await asyncio.sleep(0.04)


async def run_clip(client, pcm, speech_end_s, second=None, timeout=30):
    tb = ToolBox()
    calls, transcript, out_text = [], "", ""
    t_speech_end = None
    first_audio_ms = None
    interrupted = False
    calls_after_interrupt = []
    async with client.aio.live.connect(model=config.LIVE_MODEL,
                                       config=live.build_config()) as session:
        t0 = time.perf_counter()

        async def sender():
            nonlocal t_speech_end
            await stream(session, pcm)
            # speech ended speech_end_s into the clip; the noise tail kept streaming in real time after it
            t_speech_end = t0 + speech_end_s
            if second is not None:
                while first_audio_ms is None and time.perf_counter() - t0 < timeout:
                    await asyncio.sleep(0.05)
                await asyncio.sleep(0.8)  # let the agent talk, then barge in
                await stream(session, second)

        async def receiver():
            nonlocal first_audio_ms, interrupted, transcript, out_text
            while True:
                async for m in session.receive():
                    sc = m.server_content
                    if sc:
                        if sc.input_transcription and sc.input_transcription.text:
                            transcript += sc.input_transcription.text
                        if sc.output_transcription and sc.output_transcription.text:
                            out_text += sc.output_transcription.text
                        if sc.model_turn and first_audio_ms is None and t_speech_end:
                            for p in sc.model_turn.parts or []:
                                if p.inline_data:
                                    first_audio_ms = round((time.perf_counter() - t_speech_end) * 1000)
                        if sc.interrupted:
                            interrupted = True
                    if m.tool_call:
                        resps = []
                        for fc in m.tool_call.function_calls:
                            c = {"name": fc.name, "args": dict(fc.args or {})}
                            (calls_after_interrupt if interrupted else calls).append(c)
                            res = await tb.run(fc.name, c["args"])
                            resps.append(types.FunctionResponse(id=fc.id, name=fc.name, response=res))
                        await session.send_tool_response(function_responses=resps)

        s, r = asyncio.create_task(sender()), asyncio.create_task(receiver())
        await asyncio.sleep(timeout)
        s.cancel(); r.cancel()
    return {"calls": calls, "calls_after_interrupt": calls_after_interrupt, "first_audio_ms": first_audio_ms,
            "interrupted": interrupted, "heard": transcript.strip(), "said": out_text.strip()[:300]}


async def main():
    spec = json.load(open(os.path.join(HERE, "testset.json")))
    manifest = json.load(open(os.path.join(AUDIO, "manifest.json")))
    by = {(m["clip"], m["snr_db"]): m for m in manifest}
    client = live.make_client()
    rows = []
    only = set(filter(None, os.getenv("ONLY", "").split(",")))
    for c in spec["clips"]:
        if only and c["id"] not in only:
            continue
        for snr in spec["noise_snr_db"]:
            m = by[(c["id"], snr)]
            res = await run_clip(client, load(m["file"]), m["speech_end_s"], timeout=float(os.getenv("CLIP_TIMEOUT", "18")))
            ok = judge(c, res["calls"])
            rows.append({"clip": c["id"], "lang": c["lang"], "snr_db": snr, "pass": ok, **res})
            print(f"{c['id']:16s} snr={str(snr):5s} pass={ok} latency={res['first_audio_ms']} tools={[x['name'] for x in res['calls']]}")
    for it in spec["interruptions"]:
        if only and it["id"] not in only:
            continue
        for snr in spec["noise_snr_db"]:
            a = by[(it["first"], snr)]
            b = by[(it["id"] + "_b", snr)]
            res = await run_clip(client, load(a["file"]), a["speech_end_s"], second=load(b["file"]), timeout=26)
            ok = res["interrupted"] and judge(it, res["calls_after_interrupt"] or res["calls"])
            rows.append({"clip": it["id"], "lang": it["lang"], "snr_db": snr, "pass": ok, "kind": "interruption", **res})
            print(f"{it['id']:16s} snr={str(snr):5s} interrupted={res['interrupted']} pass={ok}")
    os.makedirs(OUTDIR, exist_ok=True)
    suffix = "_" + "_".join(sorted(only)) if only else ""
    json.dump(rows, open(os.path.join(OUTDIR, f"results{suffix}.json"), "w"), indent=1, ensure_ascii=False)
    if not only:
        write_report(rows)


def write_report(rows):
    def pct(xs):
        return f"{100 * sum(xs) / len(xs):.0f}% ({sum(xs)}/{len(xs)})" if xs else "n/a"
    lines = ["# YantraMitra voice evaluation", "",
             f"Model: `{config.LIVE_MODEL}` on Vertex AI. Each clip streamed in real time into a fresh Live session with the app's tools.", "",
             "| Condition | Tool + machine correct | Interruptions handled | Median latency (end of speech to first audio) |",
             "|---|---|---|---|"]
    for snr in [None, 5, 0]:
        sub = [r for r in rows if r["snr_db"] == snr]
        normal = [r for r in sub if r.get("kind") != "interruption"]
        intr = [r for r in sub if r.get("kind") == "interruption"]
        lats = [r["first_audio_ms"] for r in normal if r["first_audio_ms"]]
        label = "Clean speech" if snr is None else f"Plant noise, {snr} dB SNR"
        lines.append(f"| {label} | {pct([r['pass'] for r in normal])} | {pct([r['pass'] for r in intr])} | {int(statistics.median(lats)) if lats else 'n/a'} ms |")
    lines += ["", "## Per clip", "", "| Clip | Lang | SNR | Pass | Latency ms | Tools called | Heard |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        tools_ = ", ".join(c["name"] for c in r["calls"] + r["calls_after_interrupt"])
        lines.append(f"| {r['clip']} | {r['lang']} | {r['snr_db'] if r['snr_db'] is not None else 'clean'} | {'✅' if r['pass'] else '❌'} | {r['first_audio_ms']} | {tools_} | {r['heard'][:60]} |")
    lines += ["", "Noise: synthetic cement-plant floor noise (fan blade-pass tone, motor hum, rumble, metal impacts) unless a real recording was supplied. 0 dB SNR means noise as loud as the voice at the microphone."]
    open(os.path.join(OUTDIR, "report.md"), "w").write("\n".join(lines))
    print("\n".join(lines[:9]))


if __name__ == "__main__":
    asyncio.run(main())
