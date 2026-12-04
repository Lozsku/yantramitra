"""End-to-end smoke test against the deployed service: opens the same WebSocket the browser uses,
sends typed turns (no microphone needed) and prints what the agent did.

  python eval/smoke.py https://<service-url>
"""
import asyncio
import json
import sys
import time

import websockets

TURNS = [
    "Kiln ID fan lo vibration ekkuva undi, last time em chesaru?",
    "Bearing 22220 E stock hai? Work order bana do, bearing replace karna hai.",
    "Haan, kar do.",
]


async def main(url):
    ws_url = url.replace("https://", "wss://").rstrip("/") + "/ws"
    async with websockets.connect(ws_url, max_size=None) as ws:
        audio_bytes, t_sent, turn = 0, None, -1

        async def next_turn():
            nonlocal t_sent, turn
            turn += 1
            if turn < len(TURNS):
                print(f"\n>>> USER: {TURNS[turn]}")
                t_sent = time.perf_counter()
                await ws.send(json.dumps({"type": "text", "text": TURNS[turn]}))
                return True
            return False

        first = True
        deadline = time.time() + 120
        while time.time() < deadline:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=30)
            except asyncio.TimeoutError:
                print("timeout waiting for agent")
                break
            if isinstance(m, bytes):
                if t_sent:
                    print(f"[first audio after {round((time.perf_counter() - t_sent) * 1000)} ms]")
                    t_sent = None
                audio_bytes += len(m)
                continue
            ev = json.loads(m)
            t = ev["type"]
            if t == "output_transcript":
                print(ev["text"], end="", flush=True)
            elif t == "tool_call":
                print(f"\n  -> {ev['name']}({json.dumps(ev['args'], ensure_ascii=False)})")
            elif t == "tool_result":
                r = ev["result"]
                print(f"  <- {ev['name']} {'ERROR ' + r['error'] if 'error' in r else 'ok'} ({r.get('_ms')} ms)")
            elif t in ("ready", "error", "latency", "interrupted"):
                print(f"\n[{t}] {ev}")
            elif t == "turn_complete":
                if first:
                    first = False
                if not await next_turn():
                    break
        print(f"\n\naudio received: {audio_bytes / 48000:.1f} s")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
