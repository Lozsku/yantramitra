# How YantraMitra is built

This document explains how the prototype works, end to end: what each part does, why it was built that way, and how the pieces talk to each other. For the test method and full results, see [EVALUATION.md](EVALUATION.md). For spend controls, see [COSTS.md](COSTS.md).

**Live app:** https://yantramitra-8567287533.asia-south1.run.app
**Supervisor board:** https://yantramitra-8567287533.asia-south1.run.app/board
**Maintenance API docs (OpenAPI):** https://yantramitra-8567287533.asia-south1.run.app/docs

> Diagrams are drawn in Excalidraw. The editable `.excalidraw` sources sit next to each image in [`docs/diagrams/`](diagrams/), and [`scripts/diagrams/`](../scripts/diagrams/) regenerates them.

> Plant data in this repo (asset readings, manuals, SOPs, past work orders) is synthetic and written for the demo. The maintenance API, the voice pipeline and the confirm gate are real and running.

## Contents

1. [The problem in one scene](#1-the-problem-in-one-scene)
2. [System architecture](#2-system-architecture)
3. [A voice turn, step by step](#3-a-voice-turn-step-by-step)
4. [Gemini Live configuration](#4-gemini-live-configuration)
5. [Tools the agent can call](#5-tools-the-agent-can-call)
6. [Confirm, Execute, Verify](#6-confirm-execute-verify)
7. [The maintenance API](#7-the-maintenance-api)
8. [Knowledge retrieval](#8-knowledge-retrieval)
9. [Finding the right machine in noisy speech](#9-finding-the-right-machine-in-noisy-speech)
10. [Recovering from a dropped Gemini connection](#10-recovering-from-a-dropped-gemini-connection)
11. [The browser client](#11-the-browser-client)
12. [Deployment on Google Cloud](#12-deployment-on-google-cloud)
13. [Cost and abuse guards](#13-cost-and-abuse-guards)
14. [Testing](#14-testing)
15. [Results](#15-results)
16. [Known limits and next steps](#16-known-limits-and-next-steps)
17. [Code map](#17-code-map)

---

## 1. The problem in one scene

A technician stands next to the Kiln-2 induced draft (ID) fan in a cement plant. It is loud, they are wearing gloves, and the fan's vibration alarm is on. The fix is probably written down somewhere: a section of the OEM manual, a work order from last March, a shift log. But that knowledge sits in English documents on a desktop in the control room, and the technician thinks in Telugu.

YantraMitra lets them ask out loud, at the machine, in their own language:

> *"Kiln ID fan lo vibration ekkuva undi, last time em chesaru?"*
> (The Kiln ID fan's vibration is high. What did we do last time?)

The agent reads the live readings, finds the manual section and the past work order, answers in Telugu with its sources, and when asked, raises the work order and the permit. It never writes anything until the technician says yes.

## 2. System architecture

Everything runs as one container on Cloud Run. Gemini models are reached through Vertex AI. Persistent maintenance records live in Firestore.

<p align="center"><img src="diagrams/architecture.png" alt="System architecture" width="860"></p>

Design choices worth calling out:

* **The maintenance API is called over HTTP, even though it lives in the same container.** The agent's tools only know a base URL (`CMMS_BASE_URL`) and an API key. Pointing that URL at an SAP PM or IBM Maximo adapter is a configuration change, not a code change. This was the reviewers' second ask from the idea round.
* **The server sits between the browser and Gemini.** The browser never holds Google credentials. The server runs the tools, enforces the confirm gate, applies usage limits and measures latency.
* **One small service.** Cloud Run with `min-instances 0` and `max-instances 1` keeps cost near zero when idle and makes the in-memory session state simple.

## 3. A voice turn, step by step

This is the full path of one question and one confirmed action.

<p align="center"><img src="diagrams/voice_turn.png" alt="One voice turn, from question to verified work order" width="760"></p>

Things to notice:

* Audio flows continuously. The browser sends small binary frames; the server forwards them straight to Gemini. Gemini's own voice activity detection decides when the technician has finished.
* Tool calls happen inside the Live session. Gemini decides which tool to call; the server runs it and returns the result in the same session, so the spoken answer is grounded in real data.
* The browser gets a side channel of JSON events (transcripts, tool calls, tool results, latency, token usage) to draw the conversation, the sources panel and the agent actions log.

## 4. Gemini Live configuration

`app/live.py: build_config()` sets up the session. Each setting was chosen for a loud plant floor.

| Setting | Value | Why |
|---|---|---|
| Model | `gemini-3.8-live` on Vertex AI (`us`) | Native audio in and out. Handles code-mixed Indian languages without a separate speech-to-text step. |
| Response modality | `AUDIO` | The technician's hands are busy; they listen. |
| Input and output transcription | on | Drives the on-screen conversation and the evaluation. |
| Voice | `Kore` (prebuilt, set by `VOICE`) | One consistent voice across languages; changeable per site. |
| Start-of-speech sensitivity | `LOW` | Plant noise should not be mistaken for the start of speech. |
| End-of-speech sensitivity | `HIGH`, silence 500 ms | Answer soon after the technician stops talking. |
| Prefix padding | 200 ms | Keeps the first syllable when speech starts in noise. |
| Tool behaviour | `BLOCKING` | Tools are fast (under 300 ms), and blocking keeps turn-taking simple and predictable. |
| Context window compression | sliding window | Longer conversations do not hit the context limit. |
| Barge-in | on (default) | The technician can cut the agent off. The server forwards `interrupted` and the browser stops playback at once. |

The system prompt (`app/prompts.py`) sets the rules the model follows:

* Reply in the technician's language, including mixed speech, and keep technical terms like "bearing" in English. Short sentences, numbers said with units.
* Never guess plant facts. Use tools for readings, documents and history. When a symptom is described, check live status and search the knowledge base before answering.
* Name the document used ("manual section 6.3", "work order 48213").
* For actions: propose, say the read-back, stop and wait. Call `confirm_action` only after a clear yes (yes, haan, avunu, sare, kar do). Report the record number the system returns.
* Jobs that need a stop or lockout need a permit, which only the shift in-charge approves. Never advise bypassing an interlock. If unsure what was heard, ask.

## 5. Tools the agent can call

All tools are declared in `app/tools.py: DECLARATIONS` and executed by `ToolBox.run()`.

| Tool | Reads or writes | What it does |
|---|---|---|
| `get_asset_status` | read | Live readings, limits and active alarms for a machine named in speech. |
| `search_knowledge` | read | Top 3 passages from manuals, SOPs, shift logs and past work orders, with IDs for citation. |
| `get_work_order_history` | read | Past work orders for the machine: problem, cause, action, downtime. |
| `check_spare_stock` | read | Stock and location of a part from the maintenance API. |
| `propose_work_order` | draft only | Builds a work order draft and a read-back sentence. Writes nothing. |
| `propose_permit` | draft only | Builds a permit-to-work request with hazards. Writes nothing. |
| `confirm_action` | **write** | Executes a draft, only after the technician has answered the read-back. |
| `cancel_action` | none | Drops a draft. |

Every result goes back to Gemini as structured JSON, and a copy goes to the browser for the agent actions panel, with the time each tool took.

## 6. Confirm, Execute, Verify

The idea round promised that the agent would never act without a spoken yes. A rule in the prompt is not enough for that: a model can still call a write tool in the same breath as proposing it. So the rule is enforced in code.

<p align="center"><img src="diagrams/confirm_execute_verify.png" alt="Confirm, Execute, Verify flow" width="855"></p>

How it works in `app/tools.py`:

1. **Confirm.** `propose_*` stores the draft with the current user turn number and returns a `read_back` sentence that Gemini speaks: *"P1 work order for Kiln-2 ID fan: replace DE bearing, reserve 1 x 22220 E. Shall I create it?"* The browser shows a green "Waiting for your yes" card. Nothing is written.
2. **Gate.** The server counts technician turns (`note_user_turn()` runs on voice activity or a typed message). `confirm_action` checks `user_turns > draft.turn`. If the technician has not spoken since the read-back, it returns `BLOCKED` and the model has to ask.
3. **Execute.** The draft is POSTed to the maintenance API with the API key.
4. **Verify.** For work orders, the tool reads the record back with a GET and checks it is `OPEN` before returning `verified: true`. Only then does the agent say it is done, and the card turns blue with the work order number.
5. **Permits need a person.** A permit is created as `PENDING_APPROVAL`. Only a supervisor can approve it on the board. The agent cannot.
6. **Refuse, don't promise.** If a part is out of stock, the API returns 409 and the agent says so instead of creating a work order that cannot be done.

| Read-back, waiting for yes | After "Haan, kar do": created and verified |
|---|---|
| ![Read-back card](images/01_readback.jpg) | ![Work order verified](images/02_work_order_verified.jpg) |

## 7. The maintenance API

`app/cmms.py` is a small CMMS (computerised maintenance management system) exposed as a REST API under `/api/cmms`, with OpenAPI docs at `/docs`. It replaces the mock from the idea round.

| Method | Path | Purpose |
|---|---|---|
| GET | `/work-orders` | List work orders (optionally by asset). |
| GET | `/work-orders/{id}` | Read one work order (used for verification). |
| POST | `/work-orders` | Create a work order and reserve spares. Needs `X-API-Key`. |
| PATCH | `/work-orders/{id}` | Update status. Needs `X-API-Key`. |
| GET | `/spares`, `/spares/{part}` | Stock, reserved quantity and store location. |
| GET | `/permits` | List permits. |
| POST | `/permits` | Create a permit request. Needs `X-API-Key`. |
| POST | `/permits/{id}/approve` | Supervisor approval. |

Storage is pluggable (`app/store.py`): Firestore in production, SQLite for local runs and tests. IDs come from atomic counters (work orders start at WO-51876, permits at PTW-1191). The store seeds itself on first use, so a new deployment works without a manual step.

Because the agent reaches this API only over HTTP, a real deployment would put an adapter with the same contract in front of SAP PM or Maximo and change `CMMS_BASE_URL`.

<p align="center"><img src="images/04_supervisor_board.jpg" alt="Supervisor board" width="760"></p>

*The supervisor board reads the same API every 3 seconds: the permit the agent raised waits for approval, the new work orders are open, and the bearing shows as reserved in stores.*

## 8. Knowledge retrieval

`app/knowledge.py` searches manual sections, SOPs, shift logs and every past work order (turned into a short text record).

<p align="center"><img src="diagrams/knowledge_search.png" alt="Knowledge search flow" width="860"></p>

* **Keyword scoring always works,** even offline, and includes a small synonym list for plant words people actually say.
* **Embeddings are added when Vertex AI is reachable,** so a Telugu or Hindi query can still land on an English manual page.
* **Asset filtering** boosts passages for the machine being discussed.
* **Every passage carries an ID.** Gemini is told to cite it, and the browser shows the cited items in the Sources panel.

In production this same tool would query Gemini Enterprise data stores over the plant's real document library (see [GEMINI_ENTERPRISE.md](GEMINI_ENTERPRISE.md)).

## 9. Finding the right machine in noisy speech

The first evaluation run showed one clear failure: in noise, Gemini heard "Raw Mill Bag House fan" as "Ramul Bhaag House fan", and the exact-match lookup found nothing. `app/plant.py: find_asset()` now tries three steps:

<p align="center"><img src="diagrams/asset_lookup.png" alt="Finding the machine in noisy speech" width="626"></p>

When nothing matches, the tool returns the list of known machines and a hint to ask, so the agent asks "which machine?" instead of guessing. After this fix, the failing clip passed in clean speech and at 0 dB. At 5 dB, the agent asked which machine instead of guessing, which the test counts as a miss.

## 10. Recovering from a dropped Gemini connection

During testing, the Gemini Live service once closed the connection with error 1006 ("abnormal closure, internal"). The technician's browser stayed connected, but a new Gemini session started with no memory, so the agent asked "which machine?" again.

`app/live.py` now recovers without the technician noticing much:

<p align="center"><img src="diagrams/reconnect.png" alt="Recovering from a dropped Gemini connection" width="677"></p>

* A rolling `History` keeps the last 12 transcript lines and tool results for the session.
* Only connection errors are retried (1006, 1011, connection closed, unavailable), up to `LIVE_RECONNECTS` times (default 2), within the same 5 minute session budget.
* The `ToolBox` (open drafts and the turn counter) survives the reconnect, so a half-confirmed work order is neither lost nor created twice.
* A test (`test_dropped_live_connection_resumes_with_context`) simulates the drop and checks that the second session receives the earlier conversation.

## 11. The browser client

`static/index.html`, `static/app.js`, `static/style.css` and `static/board.html`. No build step and no framework.

* **Microphone capture** uses an AudioWorklet that downsamples from the device rate (often 48 kHz) to 16 kHz mono PCM16 and sends 40 ms frames. Echo cancellation and noise suppression are requested from the browser.
* **Playback** schedules 24 kHz PCM chunks back to back. On `interrupted`, all queued audio stops at once, so barge-in feels immediate.
* **Typing mode** opens a session without a microphone, which helps for demos and noisy video calls.
* **Panels:** live readings for the machine being discussed, the conversation, sources used, an agent actions log with tool timings, the confirm card, and latency and token counters.

<p align="center"><img src="images/03_permit_requested.jpg" alt="Permit requested" width="760"></p>

*Typing mode: the agent drafts a permit for WO-51878, reads it back, and after "Haan, bhejo" sends PTW-1192 for supervisor approval.*

## 12. Deployment on Google Cloud

<p align="center"><img src="diagrams/deployment.png" alt="Deployment on Google Cloud" width="980"></p>

* `scripts/setup_cost_guard.sh` runs first: it creates the budget, the Pub/Sub topic and the billing cut-off function.
* `scripts/deploy.sh` builds the image from source with Cloud Build (`gcloud run deploy --source`), creates the service account with only the roles it needs, and deploys to Cloud Run with the limits above. IAM bindings are retried because new service accounts take a few seconds to appear.
* The app starts even if Firestore permissions are still propagating. It seeds data lazily on the first request instead of at startup.
* Session affinity keeps a technician's WebSocket on the same instance.

## 13. Cost and abuse guards

| Guard | Where | Setting |
|---|---|---|
| Budget on gross cost with automatic billing cut-off | Cloud Billing, Pub/Sub, Cloud Function | INR 5,000; alerts at 50, 90, 100% |
| Scale to zero, one instance max | Cloud Run | min 0, max 1 |
| Session length | `app/guard.py` | 5 minutes |
| Concurrent sessions | `app/guard.py` | 3 |
| Sessions per IP | `app/guard.py` | 12 per hour |
| Voice minutes per day | `app/guard.py` | 120 for the whole service |
| Pause switch | env var | `SERVICE_ENABLED=0` |

<p align="center"><img src="diagrams/kill_switch.png" alt="Budget kill switch" width="980"></p>

Details are in [COSTS.md](COSTS.md).

## 14. Testing

**Offline tests** (`pytest -q`, 9 tests, no network needed):

* Asset lookup, including garbled names, and live readings.
* Knowledge search finds the right troubleshooting section and past work orders.
* Maintenance API writes are refused without the API key.
* The confirm gate blocks a same-turn confirm, then creates and verifies the record after a new turn.
* Permits need human approval; out-of-stock spares are refused.
* The whole WebSocket voice loop against a scripted fake Gemini Live session (greeting, speech, tool call, spoken answer, interruption).
* A dropped Gemini connection resumes with the earlier conversation.

**Live voice evaluation** (`eval/`): real Gemini Live sessions fed with recorded speech in five languages, mixed with plant noise. See [EVALUATION.md](EVALUATION.md).

**End-to-end check on the deployed app**: a Telugu question, a Hindi request for stock and a work order, a spoken confirm, a permit, and approval on the board. The screenshots in this document come from that run.

## 15. Results

| What | Result |
|---|---|
| Voice test runs passed (5 languages, clean and noisy) | **26 of 27** |
| Right tool on the right machine: clean / 5 dB SNR / 0 dB SNR | **100% / 88% / 100%** |
| Mid-answer interruptions handled | **3 of 3** (every noise level) |
| Median time from end of speech to first spoken word | **1.8 s** (measured over all runs) |
| Tool latency (maintenance API write + read-back) | about 120 to 220 ms |
| Work orders created only after a spoken yes | enforced by code; same-turn confirms blocked in tests |
| Records verified by read-back before the agent says "done" | every work order |
| Offline tests | 9 of 9 passing |

What this shows against the reviewers' two asks:

1. **"Test Telugu and Hindi mid-sentence interruptions in real 85 dB plant noise."** Telugu, Hindi, Hinglish, Tamil, Marathi and English questions, plus a Hindi interruption that cuts off a Telugu answer, were streamed at real speed into live Gemini sessions with plant noise as loud as the voice (0 dB SNR). The agent picked the right tool and machine in 26 of 27 runs and handled every interruption. The noise was synthetic, not a recording from a working plant; that is the next test.
2. **"Connect the mocked CMMS to a live maintenance API."** Done. Work orders, spares and permits go through a persistent REST API on Firestore, with key-protected writes, read-back verification and a supervisor approval step.

## 16. Known limits and next steps

| Limit | Plan |
|---|---|
| Latency is about 1.8 s, not the under 1 s goal from the idea round. Most of it is the 500 ms end-of-speech wait plus tool round trips. | Speak a short acknowledgement while tools run; tune the silence wait per site; move the Live endpoint closer to India when available. |
| Noise is synthetic. | Record 30 minutes at a working kiln and rerun the same test set (drop the file in `eval/audio/plant_noise.wav`). |
| Plant data is synthetic. | Connect a real historian (OPC UA or PI) behind `plant.py`, and an SAP PM or Maximo adapter behind the maintenance API. |
| Gemini Enterprise is designed for but not switched on. | Register the text agent and the knowledge tool with Gemini Enterprise once a plant tenant exists (see [GEMINI_ENTERPRISE.md](GEMINI_ENTERPRISE.md)). |
| Reconnects replay a summary, not the full session. | Use Live API session resumption handles for a seamless reconnect. |
| No sign-in. | Add plant SSO and tie work orders to the technician's ID. |

## 17. Code map

```
app/
  main.py        FastAPI app: pages, /ws, /api/plant, /api/chat, startup
  live.py        Gemini Live bridge, latency measurement, reconnect with context
  tools.py       tool declarations, ToolBox, confirm gate, verification
  prompts.py     system prompt and greeting
  plant.py       assets, simulated readings and alarms, fuzzy machine lookup
  knowledge.py   hybrid keyword + embedding search with citations
  cmms.py        maintenance REST API (work orders, spares, permits)
  store.py       Firestore and SQLite storage
  textagent.py   typed questions through Gemini Flash with read-only tools
  guard.py       session, IP and daily limits, pause switch
  config.py      settings from environment variables
static/          technician app and supervisor board
data/            synthetic assets, manuals, SOPs, shift logs, work-order history
eval/            test set, audio generation, live evaluation, report
cost_guard/      budget kill switch Cloud Function
scripts/         cost guard setup and deployment
tests/           offline tests
docs/            this guide, evaluation, costs, Gemini Enterprise notes
```
