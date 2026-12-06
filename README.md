# YantraMitra

**A hands-free voice co-pilot for plant maintenance technicians.** Ask in Telugu, Hindi, Tamil, Marathi or English (mixed speech is fine), get an answer from the plant's own manuals, SOPs, reliability wiki, shift chats, past work orders and live sensor data, and get the work order done after a spoken read-back.

Built for *Build with Google Gemini* (Hack2skill), PS 01: Voice-Powered Enterprise Knowledge & Decision Agent.

> Plant data, manuals and history in this repo are **synthetic**, written for the demo.

**Try it:** https://yantramitra-8567287533.asia-south1.run.app (supervisor board at `/board`, API docs at `/docs`)

<p align="center"><img src="docs/images/02_work_order_verified.jpg" alt="YantraMitra: Telugu question, sources, verified work order" width="760"></p>

## Documentation

* [How it is built](docs/IMPLEMENTATION.md): architecture, voice turn sequence, Confirm-Execute-Verify, maintenance API, retrieval, reconnects, deployment, with diagrams and screenshots
* [Voice evaluation](docs/EVALUATION.md): languages, interruptions and plant noise, method and results
* [Making changes and deploying](docs/DEVELOPING.md): where everything lives, how to test, deploy, roll back and read logs
* [Cost safety](docs/COSTS.md) and [Gemini Enterprise plan](docs/GEMINI_ENTERPRISE.md)

## Results

| | |
|---|---|
| Voice test runs passed (Telugu, Hindi, Tamil, Marathi, English; clean, 5 dB and 0 dB SNR plant noise) | **26 of 27** |
| Mid-answer interruptions handled | **3 of 3** |
| Median time from end of speech to first spoken word | **1.8 s** |
| Work orders written only after a spoken yes, verified by read-back | enforced in code on the transcript, and tested |
| Plant documents searched | 19 (manuals, SOPs, wiki, Telugu and Hindi shift chats, tickets) in Vertex AI Search |

## What it does

A technician at a noisy kiln fan says *"Kiln ID fan lo vibration ekkuva undi, last time em chesaru?"*

1. **Gemini Live API** hears the code-mixed speech (native audio, barge-in supported).
2. The agent calls tools: live readings and alarms, a Vertex AI Search query across manuals, SOPs, the reliability wiki, shift chats and tickets, and past work orders.
3. It answers in Telugu, naming its sources (manual section 6.3, WO-48213). The answer can come from a chat in another language: the night shift's Telugu message that the bearing's grease nipple is jammed explains why the bearing is heating up.
4. *"Cooler fan 3 abhi normal hai, par current baar baar upar jaata hai. Pichle 5 minute mein kya hua?"* → it reads the **last minutes of every reading** from the historian, not just the current value: the current is a normal 505 A now but crossed its 540 A alarm twice in 5 minutes. The machine card shows the same in 5, 15 or 30 minute charts, and the agent's moves between machines are shown as it happens.
5. *"Work order bana do"* → it drafts the work order and **reads it back**.
6. Only after the technician says yes does it **execute** against the maintenance API, then **verifies** by reading the record back before saying it is done. The yes is checked in code on what was heard ("haan, lekin P2 rakho" is not a yes), and the technician's words are stored on the record, with the **evidence** it rests on: readings and alarms at that moment, the trend, the documents found and past work orders checked. The supervisor sees it under *Evidence* on the board.
7. Jobs that need isolation become a **permit request** that only a shift in-charge can approve on the supervisor board (Google sign-in or supervisor PIN).

Past conversations stay in History for 30 days to read or continue. The mic turns off after 10 s of silence, the app suggests noisy-area mode (hold to talk) when the floor is loud, and on a phone the page becomes Chat, Machine, Plant and Agent tabs with the mic at the bottom.

## Architecture

```
Browser (mic 16 kHz PCM) ──WebSocket──► Cloud Run: FastAPI
                                          │  live.py  ── Gemini Live API (gemini-3.8-live, Vertex AI)
                                          │  tools.py ── confirm → execute → verify gate
                                          │     ├─ plant.py      live readings + alarms (historian, simulated)
                                          │     ├─ knowledge.py  ── Vertex AI Search (manuals, SOPs, wiki,
                                          │     │                   shift chats, tickets; local index fallback)
                                          │     └─ HTTP ──► Maintenance API (/api/cmms, Firestore)
                                          │                   work orders · spares · permits
                                          └─ /board  supervisor view + permit approval
```

* The maintenance system is a **real, persistent REST API** (Firestore-backed, `X-API-Key` on writes, OpenAPI docs at `/docs`). The agent reaches it over HTTP through `CMMS_BASE_URL`, so pointing it at an SAP PM or Maximo adapter is a configuration change.
* The confirm gate is enforced **in code**, not only in the prompt: `confirm_action` is refused until the technician has answered the read-back with a yes, judged on the transcript (`app/consent.py`).
* The plant documents are in a **Vertex AI Search** data store, the same kind Gemini Enterprise searches. `engineer_agent/` is the typed door: an ADK agent with Vertex AI Search grounding and read-only plant tools, ready for Agent Engine and Gemini Enterprise (see `docs/GEMINI_ENTERPRISE.md`).

## Run locally

```bash
pip install -r requirements.txt
gcloud auth application-default login
GOOGLE_CLOUD_PROJECT=<project> uvicorn app.main:app --port 8080
# open http://localhost:8080  (Chrome, headset recommended)
pytest -q   # offline tests, including the WebSocket loop with a fake Live session
```

## Deploy (Cloud Shell)

```bash
PROJECT_ID=<project> BILLING_ACCOUNT=<id> ./scripts/setup_cost_guard.sh   # first: budget + automatic billing cut-off
PROJECT_ID=<project> python3 scripts/setup_search.py                       # plant documents into Vertex AI Search
PROJECT_ID=<project> ./scripts/deploy.sh
```

## Voice evaluation (noise, languages, interruptions)

```bash
python eval/make_audio.py                       # TTS test set + plant-noise mixes (clean, 5 dB, 0 dB SNR)
CMMS_BASE_URL=https://<service>/api/cmms GOOGLE_CLOUD_PROJECT=<project> python -m eval.run_eval
cat eval/out/report.md
```

Put a real plant-floor recording at `eval/audio/plant_noise.wav` (16 kHz mono) to replace the synthetic noise.

## Cost safety

See `docs/COSTS.md`: a project-only budget on gross cost with an automatic billing cut-off, Cloud Run capped at one instance with scale-to-zero, 5-minute sessions, a daily voice-minute cap and a one-command pause switch.

## License

MIT
