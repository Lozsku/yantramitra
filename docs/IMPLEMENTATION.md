# How YantraMitra is built

This document explains how the prototype works, end to end: what each part does, why it was built that way, and how the pieces talk to each other. For the test method and full results, see [EVALUATION.md](EVALUATION.md). For spend controls, see [COSTS.md](COSTS.md).

**Live app:** https://yantramitra-8567287533.asia-south1.run.app
**Supervisor board:** https://yantramitra-8567287533.asia-south1.run.app/board
**Maintenance API docs (OpenAPI):** https://yantramitra-8567287533.asia-south1.run.app/docs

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

```mermaid
flowchart LR
    subgraph Floor["Plant floor"]
        T["Technician<br/>phone or laptop browser<br/>mic 16 kHz PCM, speaker 24 kHz"]
    end
    subgraph Office["Control room"]
        S["Supervisor<br/>/board"]
    end

    subgraph CR["Cloud Run service: yantramitra (asia-south1)"]
        direction TB
        WS["/ws WebSocket bridge<br/>app/live.py"]
        TB["ToolBox + confirm gate<br/>app/tools.py"]
        PL["Plant readings and alarms<br/>app/plant.py"]
        KN["Hybrid knowledge search<br/>app/knowledge.py"]
        API["Maintenance REST API<br/>/api/cmms (app/cmms.py)"]
        TXT["/api/chat text agent<br/>app/textagent.py"]
        G["Usage guard and kill switch<br/>app/guard.py"]
    end

    subgraph VX["Vertex AI"]
        LIVE["Gemini Live API<br/>gemini-3.8-live<br/>native audio"]
        FLASH["Gemini Flash<br/>gemini-3.8-flash"]
        EMB["gemini-embedding-001"]
    end

    FS[("Firestore<br/>work orders, spares,<br/>permits, counters")]

    T <-->|"audio + JSON events"| WS
    WS <-->|"bidirectional stream"| LIVE
    WS --> TB
    TB --> PL
    TB --> KN
    KN -.->|"query embeddings"| EMB
    TB -->|"HTTP + X-API-Key"| API
    API <--> FS
    S <-->|"poll every 3 s, approve"| API
    TXT --> FLASH
    TXT --> TB
    WS --> G
```

Design choices worth calling out:

* **The maintenance API is called over HTTP, even though it lives in the same container.** The agent's tools only know a base URL (`CMMS_BASE_URL`) and an API key. Pointing that URL at an SAP PM or IBM Maximo adapter is a configuration change, not a code change. This was the reviewers' second ask from the idea round.
* **The server sits between the browser and Gemini.** The browser never holds Google credentials. The server runs the tools, enforces the confirm gate, applies usage limits and measures latency.
* **One small service.** Cloud Run with `min-instances 0` and `max-instances 1` keeps cost near zero when idle and makes the in-memory session state simple.

## 3. A voice turn, step by step

This is the full path of one question and one confirmed action.

```mermaid
sequenceDiagram
    autonumber
    actor Tech as Technician
    participant B as Browser (app.js)
    participant L as live.py
    participant G as Gemini Live API
    participant T as ToolBox (tools.py)
    participant M as Maintenance API
    participant F as Firestore

    Tech->>B: taps mic
    B->>L: open /ws
    L->>L: guard.try_start(ip)
    L->>G: connect(config: tools, VAD, transcription)
    L->>G: greeting prompt
    G-->>B: "Namaste, which machine?" (audio + transcript)

    Tech->>B: "Kiln ID fan lo vibration ekkuva undi..."
    B->>L: PCM16 frames every 40 ms
    L->>G: send_realtime_input(audio)
    G-->>L: input transcription (te)
    G-->>L: tool_call get_asset_status("kiln id fan")
    L->>T: run tool
    T-->>L: vibration 6.6 mm/s, DE bearing 77 C, 1 alarm
    G-->>L: tool_call get_work_order_history
    L->>T: run tool
    T-->>L: WO-48213, WO-46102
    L->>G: send_tool_response
    G-->>B: spoken answer in Telugu + transcript
    L-->>B: latency, tool log, sources

    Tech->>B: "Bearing stock hai? Work order bana do."
    G-->>L: check_spare_stock, then propose_work_order
    T-->>L: draft D-8b4668 (nothing written)
    G-->>B: reads the work order back, asks for yes

    Tech->>B: "Haan, kar do."
    L->>T: note_user_turn()
    G-->>L: confirm_action(D-8b4668)
    T->>M: POST /work-orders
    M->>F: write WO-51878, reserve 1 x 22220 E
    T->>M: GET /work-orders/WO-51878
    M-->>T: status OPEN (verified)
    G-->>B: "Work order WO-51878 create chesanu."
```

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

```mermaid
stateDiagram-v2
    [*] --> Drafted: propose_work_order / propose_permit
    Drafted --> Drafted: confirm_action in the same turn<br/>BLOCKED, ask and wait
    Drafted --> Cancelled: cancel_action or "no"
    Drafted --> Executing: confirm_action after a new<br/>technician turn
    Executing --> Failed: API refused (for example 409 out of stock)
    Executing --> Verifying: POST succeeded
    Verifying --> Done: GET returns the record, status OPEN
    Done --> [*]
    Cancelled --> [*]
    Failed --> [*]
```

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

![Supervisor board](images/04_supervisor_board.jpg)

*The supervisor board reads the same API every 3 seconds: the permit the agent raised waits for approval, the new work orders are open, and the bearing shows as reserved in stores.*

## 8. Knowledge retrieval

`app/knowledge.py` searches manual sections, SOPs, shift logs and every past work order (turned into a short text record).

```mermaid
flowchart LR
    Q["Query from Gemini<br/>e.g. 'vibration impeller kiln ID fan'"] --> K["Keyword score<br/>tokens + plant synonyms<br/>(vib, kampan -> vibration)"]
    Q --> E["Embedding score<br/>gemini-embedding-001<br/>(multilingual)"]
    K --> C["Combine scores<br/>+ boost if asset matches"]
    E --> C
    C --> R["Top 3 passages<br/>with IDs: MAN-IDF-01 §6.3,<br/>WO-48213, SOP-LOTO-03"]
```

* **Keyword scoring always works,** even offline, and includes a small synonym list for plant words people actually say.
* **Embeddings are added when Vertex AI is reachable,** so a Telugu or Hindi query can still land on an English manual page.
* **Asset filtering** boosts passages for the machine being discussed.
* **Every passage carries an ID.** Gemini is told to cite it, and the browser shows the cited items in the Sources panel.

In production this same tool would query Gemini Enterprise data stores over the plant's real document library (see [GEMINI_ENTERPRISE.md](GEMINI_ENTERPRISE.md)).

## 9. Finding the right machine in noisy speech

The first evaluation run showed one clear failure: in noise, Gemini heard "Raw Mill Bag House fan" as "Ramul Bhaag House fan", and the exact-match lookup found nothing. `app/plant.py: find_asset()` now tries three steps:

```mermaid
flowchart TD
    A["Spoken machine name"] --> B{"Exact asset ID?<br/>e.g. KL2-IDF-01"}
    B -- yes --> OK["Asset found"]
    B -- no --> C{"Alias contained in text?<br/>'kiln id fan', 'raw mill fan'"}
    C -- yes --> OK
    C -- no --> D{"Fuzzy match on letters only<br/>difflib ratio >= 0.6"}
    D -- yes --> OK
    D -- no --> E["Return error + list of known machines<br/>+ hint: ask the technician"]
```

When nothing matches, the tool returns the list of known machines and a hint to ask, so the agent asks "which machine?" instead of guessing. After this fix, the failing clip passed in clean speech and at 0 dB. At 5 dB, the agent asked which machine instead of guessing, which the test counts as a miss.

## 10. Recovering from a dropped Gemini connection

During testing, the Gemini Live service once closed the connection with error 1006 ("abnormal closure, internal"). The technician's browser stayed connected, but a new Gemini session started with no memory, so the agent asked "which machine?" again.

`app/live.py` now recovers without the technician noticing much:

```mermaid
sequenceDiagram
    participant B as Browser
    participant L as live.py
    participant G1 as Gemini session 1
    participant G2 as Gemini session 2
    B->>L: conversation in progress
    L->>G1: audio, tool responses
    G1--xL: 1006 abnormal closure
    L-->>B: "reconnecting" event
    L->>G2: connect (same config)
    L->>G2: system note: last 12 transcript lines,<br/>recent tool results, open drafts
    L-->>B: "resumed" event
    B->>L: "Permit pampinchu"
    L->>G2: continues with full context
```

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

![Permit requested](images/03_permit_requested.jpg)

*Typing mode: the agent drafts a permit for WO-51878, reads it back, and after "Haan, bhejo" sends PTW-1192 for supervisor approval.*

## 12. Deployment on Google Cloud

```mermaid
flowchart TB
    subgraph P["Project yantramitra-516713"]
        CR["Cloud Run: yantramitra<br/>asia-south1, min 0, max 1,<br/>concurrency 20, timeout 3600 s,<br/>session affinity"]
        SA["Service account<br/>roles: aiplatform.user,<br/>datastore.user"]
        FS[("Firestore Native<br/>asia-south1")]
        AR["Artifact Registry<br/>container image"]
        BUD["Budget yantramitra-cap<br/>INR 5,000, gross cost"]
        PS["Pub/Sub topic<br/>budget-alerts"]
        CF["Cloud Function stop-billing<br/>gen2, asia-south1"]
    end
    VX["Vertex AI<br/>Gemini Live (us), Flash (us-central1)"]
    CR --> SA
    SA --> VX
    SA --> FS
    AR --> CR
    BUD --> PS --> CF
    CF -->|"unlinks billing at 100%"| P
```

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

```mermaid
flowchart LR
    A["Billing reports cost"] --> B{"cost >= budget?"}
    B -- no --> C["Alert email only"]
    B -- yes --> D["stop-billing function"]
    D --> E["Unlink billing account<br/>from project"]
    E --> F["All paid services stop.<br/>Nothing more is charged."]
```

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
