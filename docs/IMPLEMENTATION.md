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
11. [Interruptions, memory and sign-in](#11-interruptions-memory-and-sign-in)
12. [The browser client](#12-the-browser-client)
13. [Deployment on Google Cloud](#13-deployment-on-google-cloud)
14. [Cost and abuse guards](#14-cost-and-abuse-guards)
15. [Testing](#15-testing)
16. [Results](#16-results)
17. [Known limits and next steps](#17-known-limits-and-next-steps)
18. [Code map](#18-code-map)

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
* The browser gets a side channel of JSON events (transcripts, tool calls, tool results, machine focus changes, latency, token usage) to draw the conversation, the sources panel and the agent actions log.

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
| Expected languages | `language_codes`: te-IN, hi-IN, ta-IN, mr-IN, en-IN | Narrows the recogniser to the five languages technicians use instead of guessing among all languages. |
| Plant vocabulary | `custom_vocabulary`: machine names, asset IDs, part numbers, plant words | Biases recognition toward words like "ID fan", "22220 E" and "KL2-IDF-01" that general speech models mishear. The same list, with each machine's spoken aliases, is in the system prompt so the model maps what it hears to a real machine. If a model version rejects these fields, the session falls back to plain transcription and logs it. |
| Push-to-talk mode | automatic detection `disabled`, client sends activity start and end | For very loud areas, see section 11. |
| Activity handling | `START_OF_ACTIVITY_INTERRUPTS` | A new technician turn always cuts the current answer. |
| Tool behaviour | `BLOCKING` | Tools are fast (under 300 ms), and blocking keeps turn-taking simple and predictable. |
| Context window compression | sliding window | Longer conversations do not hit the context limit. |
| Barge-in | on (default) | The technician can cut the agent off. The server forwards `interrupted` and the browser stops playback at once. |

The system prompt (`app/prompts.py`) sets the rules the model follows:

* Reply in the technician's language, including mixed speech, and keep technical terms like "bearing" in English. Numbers said with units.
* Answer only what was asked, in one or two short sentences, leading with the answer. Offer more instead of giving it. After an interruption, the old answer is finished.
* Never guess plant facts. Use tools for readings, documents and history. When a symptom is described, check live status and search the knowledge base before answering.
* Name the document used ("manual section 6.3", "work order 48213").
* For actions: propose, say the read-back, stop and wait. Call `confirm_action` only after a clear yes (yes, haan, avunu, sare, kar do). Report the record number the system returns.
* Jobs that need a stop or lockout need a permit, which only the shift in-charge approves. Never advise bypassing an interlock. If unsure what was heard, ask.

## 5. Tools the agent can call

All tools are declared in `app/tools.py: DECLARATIONS` and executed by `ToolBox.run()`.

| Tool | Reads or writes | What it does |
|---|---|---|
| `get_asset_status` | read | Live readings, limits and active alarms for a machine named in speech. |
| `get_reading_history` | read | How each reading behaved over the last 1 to 60 minutes: start and current value, typical value, range, trend (rising, falling, steady, spiking) and every time it went past its alarm. See [Readings over time](#readings-over-time). |
| `search_knowledge` | read | Up to 4 passages from manuals, SOPs, the reliability wiki, shift chats and past work orders (Vertex AI Search), with IDs for citation. Returns nothing when nothing is relevant. |
| `get_work_order_history` | read | Work orders for the machine from the maintenance API, newest first, including ones raised minutes ago. |
| `check_spare_stock` | read | Stock and location of a part from the maintenance API. |
| `propose_work_order` | draft only | Builds a work order draft and a read-back sentence. Writes nothing. |
| `propose_permit` | draft only | Builds a permit-to-work request with hazards. Writes nothing. |
| `confirm_action` | **write** | Executes a draft, only after the technician has said yes to the read-back (checked on the transcript). |
| `cancel_action` | none | Drops a draft. |

Every result goes back to Gemini as structured JSON, and a copy goes to the browser for the agent actions panel, with the time each tool took.

### Readings over time

A single reading cannot tell a technician whether something is rising, steady or spiking now and then, and that is usually what decides the call. Cooler fan 3 shows why: its damper actuator still hunts after the calibration recorded in the Hindi electrical chat on 2 December, so motor current surges past its 540 A alarm for about 10 seconds every 2.5 minutes. Most of the time the current reads a normal 505 A.

* **Simulation.** Every reading in `app/plant.py` is a function of time (`values_at`), so the simulated historian can answer for any moment, like a real one (PI, OPC UA history, a BigQuery table).
* **Summary.** `plant.history()` works on 1-second samples (2 s beyond 30 min), so a surge of a few seconds is not missed between samples. For each reading it gives start, current, typical (median), range, change and each excursion past the alarm (when, how long, how high), with a total count. The trend word compares the medians of the first and last third of the window against the reading's normal swing, so a spike does not read as "rising". A reading that comes and goes past its alarm, or has peaks well clear of its normal swing, is **spiking**. A one-sentence summary per machine is written for the agent and the evidence.
* **Agent.** `get_reading_history(asset, minutes)` returns the summary, the per-reading figures and a coarse 10-point series, not the full series. The prompt tells it to use the tool for "pichle 5 minute", "is it going up" and anything that comes and goes, and to describe the behaviour with numbers. The typed agent (`/api/chat`) and the ADK engineer agent have it too.
* **Page.** The machine card has a 5 / 15 / 30 minute window. Each reading tile shows its value, its change over the window (coloured only when the reading is really rising or falling, by whether that direction is bad), the trend word with the number of excursions, and a line chart. The chart is a 2 px line with a light wash, the alarm limit as a labelled red hairline when it is near the data, a red dot on each peak past the alarm and a blue dot on the current value. It is at least 8% of the value tall, so the flicker of a steady reading does not look like a swing. Hover or drag for the value and how long ago. The series is thinned to about 300 points for drawing, keeping in each bucket the sample furthest from typical, so peaks survive. When the agent calls the tool, the card switches to that machine and window and says *Agent looked at this*.

## 6. Confirm, Execute, Verify

The idea round promised that the agent would never act without a spoken yes. A rule in the prompt is not enough for that: a model can still call a write tool in the same breath as proposing it. So the rule is enforced in code.

<p align="center"><img src="diagrams/confirm_execute_verify.png" alt="Confirm, Execute, Verify flow" width="855"></p>

How it works in `app/tools.py`:

1. **Confirm.** `propose_*` stores the draft with the current user turn number and returns a `read_back` sentence that Gemini speaks: *"P1 work order for Kiln-2 ID fan: replace DE bearing, reserve 1 x 22220 E. Shall I create it?"* The browser shows a green "Waiting for your yes" card. Nothing is written.
2. **Gate: a new turn, and a yes in it.** The server counts technician turns (`note_user_turn()` runs on voice activity or a typed message) and keeps what was heard in each turn (the speech transcript or the typed text). `confirm_action` first checks `user_turns > draft.turn`, then reads the technician's latest answer (`app/consent.py`):
   * common yes and no words in Telugu, Hindi, Tamil, Marathi and English, in both scripts, decide clear answers at once (*avunu*, *haan kar do*, *ஆமா* / *vaddu*, *nahi*, *नको*);
   * anything mixed or unclear (*"haan, lekin P2 rakho"*, *"problem ledu, chey"*, a garbled transcript) goes to Gemini Flash-Lite with the read-back for a one-word YES / NO / UNCLEAR;
   * only YES passes. NO returns `BLOCKED` with what was heard, so the agent cancels and proposes the change; UNCLEAR makes it ask again. If the classifier is slow or down the answer is UNCLEAR: a missed yes costs one question, a missed no would cost a wrong record.

   Before this, the gate only checked that the technician had spoken, so "no, make it P1" followed by a hasty `confirm_action` would have created the record.
3. **Execute.** The draft is POSTed to the maintenance API with the API key and the technician's exact words (`confirmation`), so every record shows what was said to approve it.
4. **Verify.** The tool reads the record back with a GET (`OPEN` for a work order, `PENDING_APPROVAL` for a permit) before returning `verified: true`. Only then does the agent say it is done, and the card turns blue with the record number. If the read-back fails, the agent says the record could not be confirmed.
5. **Permits need a person.** A permit is created as `PENDING_APPROVAL`. Only a shift in-charge can approve it on the board: a Google account listed in `SUPERVISOR_EMAILS`, or someone with the supervisor PIN. The agent's API key is not accepted for approval, so the agent cannot approve its own request.
6. **Refuse, don't promise.** If a part is out of stock, the API returns 409 and the agent says so instead of creating a work order that cannot be done.
7. **Evidence travels with the record.** While the conversation runs, the toolbox notes what the agent looked at: documents and chats returned by search, past work orders checked, and any trend it read. When a draft is made, it takes a snapshot for that machine: the readings and alarms at that moment, the last 6 sources, the past work orders, the trend summary and the conversation id. The snapshot is sent with the record (`evidence`), and the supervisor board shows it under **Evidence** next to the technician's exact words. The agent itself only gets a count back (`evidence_attached`), to keep its context small. A supervisor can see *why* a work order exists before acting on it, which is what a plant audit asks for.

| Read-back, waiting for yes | After "Haan, kar do": created and verified |
|---|---|
| ![Read-back card](images/01_readback.jpg) | ![Work order verified](images/02_work_order_verified.jpg) |

## 7. The maintenance API

`app/cmms.py` is a small CMMS (computerised maintenance management system) exposed as a REST API under `/api/cmms`, with OpenAPI docs at `/docs`. It replaces the mock from the idea round.

| Method | Path | Purpose |
|---|---|---|
| GET | `/work-orders?asset_id=` | List work orders, newest first, optionally for one machine. Past work orders are seeded here too, so history and new records come from one system. |
| GET | `/work-orders/{id}` | Read one work order (used for verification). |
| POST | `/work-orders` | Create a work order and reserve spares. Needs `X-API-Key`. |
| PATCH | `/work-orders/{id}` | Update status. Needs `X-API-Key`. |
| GET | `/spares`, `/spares/{part}` | Stock, reserved quantity and store location. |
| GET | `/permits`, `/permits/{id}` | List permits; read one (used for verification). |
| POST | `/permits` | Create a permit request. Needs `X-API-Key`. |
| POST | `/permits/{id}/approve` | Shift in-charge approval: `Authorization: Bearer <Google ID token>` of an account in `SUPERVISOR_EMAILS`, or `X-Supervisor-Pin`. 401 otherwise; 409 if already approved. |

Storage is pluggable (`app/store.py`): Firestore in production, SQLite for local runs and tests. IDs come from atomic counters (work orders start at WO-51876, permits at PTW-1191). The store seeds itself on first use, so a new deployment works without a manual step.

Because the agent reaches this API only over HTTP, a real deployment would put an adapter with the same contract in front of SAP PM or Maximo and change `CMMS_BASE_URL`.

<p align="center"><img src="images/04_supervisor_board.jpg" alt="Supervisor board" width="760"></p>

*The supervisor board reads the same API every 3 seconds: the permit the agent raised waits for approval, the new work orders are open, and the bearing shows as reserved in stores.*

## 8. Knowledge retrieval

The problem statement asks for answers from documents, tickets, wikis and chats, in several languages. The plant corpus in `data/corpus/` has all four, written for the demo plant:

| Source | Files | Published as | Example |
|---|---|---|---|
| Equipment manuals | 3 | PDF | ID fan manual: lubrication table, vibration limits, troubleshooting, bearing replacement, bolt torques |
| SOPs | 4 | PDF | lockout tagout, greasing, permit to work, confined space entry |
| Reliability wiki | 3 | HTML | Kiln-2 ID fan bad-actor page with the Nov 2025 root cause; critical spares and lead times; floor words |
| Shift chats and logs | 3 | HTML | Telugu mechanical group chat, Hindi electrical group chat, a Telugu shift log |
| Tickets | 6 | HTML | every past work order, with the fitter's notes |

**Vertex AI Search.** `scripts/setup_search.py` renders the corpus (manuals and SOPs as PDFs), uploads it to `gs://<project>-plant-docs`, and indexes it in a Vertex AI Search data store with the layout parser (tables and headings kept) and 200-token layout-based chunks. `search_knowledge` queries the search app `yantramitra-plant-search` in chunk mode, so each result is a passage, not a whole document. This is the same kind of data store a Gemini Enterprise app searches (see [GEMINI_ENTERPRISE.md](GEMINI_ENTERPRISE.md)).

On top of the search ranking, `app/knowledge.py`:

* **cites the section**: the parser keeps headings in every chunk, so a passage becomes `MAN-IDF-01 §6.5, §7.2` or `WIKI-KL2-IDF-01 (November 2025 DE bearing failure: root cause)`;
* **gives this month's field reports a small boost**: a chat from this week about a blocked grease nipple matters more than a manual page about greasing in general;
* **keeps one slot for the machine's latest field report**: when a machine is named, its best chat or ticket from the last `RECENT_DAYS` days (30) that passed the relevance threshold takes the last of the four slots if the manuals outscored it. Without this, a query the model happened to word like a manual lookup ("DE bearing greasing schedule") returned only manual and wiki pages, and the agent answered "last greased July 2025" from the work order history. With it, the live agent answered from the 28 November chat in 3 of 3 runs;
* **keeps at most two passages per document**, so a long manual cannot crowd out the chat or the ticket;
* **returns nothing when nothing is relevant** (relevance threshold), and the agent is told to say so instead of answering from general knowledge.

**Across languages.** The Telugu chat is stored in Telugu. Asked in English *"was the ID fan DE bearing greased recently?"*, the search returns that chat second, and the agent reports what it says: the grease nipple has been jammed since 28 November and the bearing has not been greased. Together with the live DE bearing temperature (rising towards 80 °C) and manual §6.5 (*a rise of more than 10 °C a day with normal vibration usually means a lubrication problem*), that is the actual diagnosis.

**Offline fallback.** If Vertex AI Search is not configured or fails, the same files are searched locally: keyword scoring with plant synonyms, plus multilingual Gemini embeddings when Vertex AI is reachable. The same threshold, recency and per-document rules apply. Tests use this path.

To change a document, edit it in `data/corpus/` and run `PROJECT_ID=<project> python scripts/setup_search.py` again (it re-imports and removes deleted documents).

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

## 11. Interruptions, memory and sign-in

Testing the deployed app showed four problems. This section explains each one and how it is fixed.

### Talking over the agent did not stop it

**Why it happened.** Gemini produces speech faster than real time. By the time the technician started talking, the whole answer was often already queued in the browser's speaker buffer. Gemini had nothing left to interrupt, so it sent no `interrupted` event, and the browser kept playing the old answer. In loud areas, Gemini's start-of-speech detector is also deliberately slow (`START_SENSITIVITY_LOW`), which delays the interruption further.

**Fix, in three layers:**

1. **The browser stops itself.** While the agent is speaking, the page watches the microphone level against a noise floor it learns while the agent is quiet. Speech louder than three times that floor for about 0.3 s stops playback at once and sends `barge_in` to the server with how many seconds of the answer were actually played.
2. **The server tells Gemini what was really heard.** It knows how much audio and transcript it sent for the answer, so it cuts the transcript at the same point and adds a note to the Live session: *the technician heard only "...", do not continue or repeat it, answer only the new question.* Any audio still arriving for the old answer is dropped.
3. **Short answers by default.** The system prompt now asks for one or two sentences (about 25 words) that lead with the number, cause or next step, and to offer more ("Want the steps?") instead of giving it. If interrupted, the old answer is finished.

`ActivityHandling.START_OF_ACTIVITY_INTERRUPTS` is also set explicitly, so a new turn always cuts the current answer on Gemini's side.

**Push-to-talk for very loud areas.** A checkbox switches the session to push-to-talk: Gemini's automatic voice detection is turned off and the technician holds the mic button while speaking. The press sends `activity_start`, which interrupts the agent immediately, and the release sends `activity_end`. Plant noise can then never start, stop or interrupt a turn by itself.

### Switching the mic off lost the conversation

**Why it happened.** Tapping the mic closed the WebSocket, which ended the Gemini session. The next tap started a fresh session with no memory. The 5-minute session limit had the same effect.

**Fix.**

* Tapping the mic now **mutes** it. The session stays open, so typing and talking continue in the same conversation. Muting also releases the microphone (the browser's recording indicator goes off) and tells Gemini the audio stream has paused; the next tap opens the mic again.
* **Conversation memory** (`app/memory.py`) is saved after every turn and every tool call: the transcript, tool calls, the machines discussed, the records raised (work orders, permits) and drafts still waiting for a yes. The current conversation is picked up again by the next session for one shift (12 hours, `MEMORY_HOURS`).
* When a new session starts, the server reloads that conversation and gives Gemini a short note: last machine, records raised, open drafts and the last 16 lines. The agent welcomes the technician back instead of greeting a stranger.
* A draft carried over from an earlier session still needs a **new** spoken yes in the new session before anything is written.

### Past conversations could not be seen or continued

**Why it happened.** The earlier conversation reached the page only inside the first message of a new voice session, so a reloaded page was blank until the technician tapped the mic. "New conversation" deleted the memory, and only the last 16 lines were ever kept, so there was nothing to go back to.

**Fix.**

* Each conversation is its own Firestore document (`conversations/<person>__<id>`, up to 300 lines). The person's index (`memory/<person>`) lists them with a title (the first question), the machines discussed, the records raised and when it was last used, and marks which one is active.
* The page asks for that index on load (`POST /api/conversations`) and shows the active conversation straight away, before any session is opened.
* **History** lists your conversations, the current one marked. Tapping one opens it in the conversation pane (tool calls and machine switches included) and makes it the active one (`/api/conversations/resume`), so talking or typing continues it; drafts from another shift are dropped rather than confirmed late. Delete asks for confirmation in place first. Pressing the mic or typing closes History, so the pane always shows the conversation being spoken in.
* **New conversation** starts a fresh one; the old one stays in History for `HISTORY_DAYS` (30), at most `MAX_CONVERSATIONS` (30) per person.
* The person is identified from the body of the request (Google ID token or the browser's random id), never the URL, and one person cannot open another's conversation id.
* Memory written by the earlier version is turned into the first conversation the first time it is read.

### Which machine is the agent working on?

The plant has four machines, but the page showed only one card, and nothing showed when the agent moved from one machine to another.

* **Plant panel**: every machine with a status dot (green normal, amber alarm, red trip), its main reading and how many are in alarm, refreshed every 5 seconds. The machine the agent is working on is outlined and tagged **Agent focus**; machines already discussed are tagged. Tapping any machine shows its readings without moving the agent.
* **Focus events**: after every tool call, the server works out which machine it was about (from the result, else from the asset asked for). When that changes, it sends `focus` and records it in the conversation. The page draws "Moved from Kiln-2 ID fan to Cooler fan 3" in the transcript, flashes the machine and its card, and updates the trail of machines at the top of the conversation.
* **Agent tools**: the eight tools are shown as chips. A chip lights up while its tool runs and counts how often it was used.

### Who is the technician? Google sign-in

Memory needs a stable key. Without sign-in, the browser keeps a random id, so memory follows that browser. With **Google sign-in** (Google Identity Services), the key is the Google account:

* The memory follows the technician to any phone or laptop.
* Work orders and permits are recorded as raised "for" that person, which a plant needs for audit.
* The server verifies the Google ID token's signature, audience and expiry against Google's public keys before trusting it. `ALLOWED_DOMAIN` restricts sign-in to one Google Workspace domain, which is how a plant would run it.

Sign-in is optional, so judges and visitors can still try the demo without an account. It switches on when `GOOGLE_CLIENT_ID` (an OAuth web client id) is set on the Cloud Run service.

## 12. The browser client

`static/index.html`, `static/app.js`, `static/style.css` and `static/board.html`. No build step and no framework.

* **Microphone capture** runs in its own 16 kHz audio context when the browser allows it, so the browser's resampler (with an anti-alias filter) converts from 48 kHz. Otherwise the AudioWorklet averages blocks of samples before decimating instead of simply dropping samples, which removes most of the aliasing that blurs consonants. Frames are 40 ms of 16 kHz mono PCM16. Echo cancellation, noise suppression and automatic gain are requested from the browser.
* **Playback** schedules 24 kHz PCM chunks back to back and tracks how much of the current answer has actually been played, for the barge-in note above.
* **Mic button:** tap to talk, tap again to mute (the session stays open, the microphone is released). In push-to-talk mode, hold to talk; the microphone is released a few seconds after the last release.
* **Mic turns itself off after 10 s with no speech.** Long enough to look at a gauge or think, short enough not to leave a microphone open on the floor. The clock is held while the agent speaks, while a tool runs and while an answer is on its way, and the last 3 seconds are counted down on screen ("say something to keep it on"). Speech is the level rising well above the learned noise floor, or a transcript arriving from Gemini, so steady machine noise does not keep the mic on.
* **Background noise meter and noisy-area mode.** While the agent is quiet, the page takes the quiet part of the last 3 seconds of microphone level (20th percentile) as the background noise and shows it as quiet, moderate or loud with its level in dB. If it stays loud (−38 dB or more) for 5 seconds, a card suggests **noisy-area mode** (push-to-talk) and turns it on in one tap; "Not now" hides it for 10 minutes. The mode itself is a switch with a one-line explanation instead of a checkbox.
* **Typing** works in the same session, with or without the mic.
* **Phones** (narrower than 760 px): the page becomes four tabs (Chat, Machine, Plant, Agent) with the mic, the type box and the noisy-area switch fixed at the bottom. The Plant tab shows how many machines are in alarm; a dot marks a tab whose content changed while you were elsewhere (the agent moved to another machine, a tool ran). Speech brings the Chat tab back; tapping a machine opens the Machine tab.
* **Panels:** live readings for the machine being discussed, with each reading's last 5, 15 or 30 minutes; the conversation with its trail of machines and History; the plant (every machine, its status and the agent's focus); the agent's tools, lit while running; sources used; an agent actions log with tool timings; the confirm card; and latency and token counters.

<p align="center"><img src="images/03_permit_requested.jpg" alt="Permit requested" width="760"></p>

*Typing mode: the agent drafts a permit for WO-51878, reads it back, and after "Haan, bhejo" sends PTW-1192 for supervisor approval.*

## 13. Deployment on Google Cloud

<p align="center"><img src="diagrams/deployment.png" alt="Deployment on Google Cloud" width="980"></p>

* `scripts/setup_cost_guard.sh` runs first: it creates the budget, the Pub/Sub topic and the billing cut-off function.
* `scripts/deploy.sh` builds the image from source with Cloud Build (`gcloud run deploy --source`), creates the service account with only the roles it needs, and deploys to Cloud Run with the limits above. IAM bindings are retried because new service accounts take a few seconds to appear.
* The app starts even if Firestore permissions are still propagating. It seeds data lazily on the first request instead of at startup.
* Session affinity keeps a technician's WebSocket on the same instance.

## 14. Cost and abuse guards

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

## 15. Testing

**Offline tests** (`pytest -q`, 22 tests, no network needed):

* Asset lookup, including garbled names, and live readings.
* Knowledge search finds the right troubleshooting section, bearing replacement and spares pages; an off-topic question returns nothing; the corpus has manuals, SOPs, wiki, chats and tickets in English, Telugu and Hindi.
* Maintenance API writes are refused without the API key.
* The confirm gate blocks a same-turn confirm, then creates and verifies the record after a new turn.
* The confirm gate needs a yes: "nahi, P1 chahiye" is blocked as a no, an unclear reply is blocked with a request to ask again, a Telugu "అవును, చేయండి" goes through and is stored on the record.
* Yes and no words in five languages and both scripts, including "yes, but..." replies that must go to the classifier.
* History comes from the maintenance API: a work order created a moment ago is first in the machine's history.
* Permits need a shift in-charge: no credentials, the agent's API key, a wrong PIN and a forged Google token are all refused; the PIN approves once.
* Out-of-stock spares are refused.
* A record carries its evidence: readings and alarms when drafted, the sources found, past work orders, the conversation id and the words of the yes; the agent only gets the counts.
* Reading history: Cooler fan 3 looks normal at one moment but its last 5 minutes show current spiking past 540 A twice; the kiln fan is past its vibration alarm the whole window; a 30-minute window counts every surge and keeps the peaks in the drawn series; a draft made after a history call carries the trend.
* A hedged model call returns the fast duplicate when the first request hangs.
* The whole WebSocket voice loop against a scripted fake Gemini Live session (greeting, speech, tool call, spoken answer, interruption).
* A dropped Gemini connection resumes with the earlier conversation.
* Memory survives a closed session: a new session on the same browser gets the earlier conversation.
* "New conversation" keeps the old one in History; the active conversation is returned on page load; another browser cannot read it; a past conversation can be continued (the next session gets its context) and deleted; memory saved by the earlier version is kept.
* A tool call about another machine moves the focus once (no marker for the same machine again), and a failed call moves nothing.
* A barge-in tells Gemini only the part of the answer that was actually heard.
* Push-to-talk turns off automatic voice detection and sends activity start and end signals.
* Muting the mic ends the audio stream without ending the conversation, even if Gemini refuses the signal.
* Speech hints (languages and plant vocabulary) are in the session config; a bad Google token is rejected.

**Live voice evaluation** (`eval/`): real Gemini Live sessions fed with recorded speech in five languages, mixed with plant noise. See [EVALUATION.md](EVALUATION.md).

**End-to-end check on the deployed app**: a Telugu question, a Hindi request for stock and a work order, a spoken confirm, a permit, and approval on the board. The screenshots in this document come from that run.

## 16. Results

| What | Result |
|---|---|
| Voice test runs passed (5 languages, clean and noisy) | **26 of 27** |
| Right tool on the right machine: clean / 5 dB SNR / 0 dB SNR | **100% / 88% / 100%** |
| Mid-answer interruptions handled | **3 of 3** (every noise level) |
| Median time from end of speech to first spoken word | **1.8 s** (measured over all runs) |
| Tool latency (maintenance API write + read-back) | about 120 to 220 ms |
| Work orders created only after a spoken yes | enforced by code: a new turn and a yes in it, checked on the transcript |
| Records verified by read-back before the agent says "done" | every work order and permit |
| Permit approval | only a shift in-charge (Google account or PIN); the agent's key is refused |
| Offline tests | 22 of 22 passing |

What this shows against the reviewers' two asks:

1. **"Test Telugu and Hindi mid-sentence interruptions in real 85 dB plant noise."** Telugu, Hindi, Hinglish, Tamil, Marathi and English questions, plus a Hindi interruption that cuts off a Telugu answer, were streamed at real speed into live Gemini sessions with plant noise as loud as the voice (0 dB SNR). The agent picked the right tool and machine in 26 of 27 runs and handled every interruption. The noise was synthetic, not a recording from a working plant; that is the next test.
2. **"Connect the mocked CMMS to a live maintenance API."** Done. Work orders, spares and permits go through a persistent REST API on Firestore, with key-protected writes, read-back verification and a supervisor approval step.

## 17. Known limits and next steps

| Limit | Plan |
|---|---|
| Latency is about 1.8 s, not the under 1 s goal from the idea round. Most of it is the 500 ms end-of-speech wait plus tool round trips. | Speak a short acknowledgement while tools run; tune the silence wait per site; move the Live endpoint closer to India when available. |
| Noise is synthetic. | Record 30 minutes at a working kiln and rerun the same test set (drop the file in `eval/audio/plant_noise.wav`). |
| Plant data is synthetic. | Connect a real historian (OPC UA or PI) behind `plant.py`, and an SAP PM or Maximo adapter behind the maintenance API. |
| Gemini Enterprise: the documents are in a Vertex AI Search data store and the ADK engineer agent is built, but neither is registered in a Gemini Enterprise app yet (needs a subscription). | Deploy `engineer_agent/` to Agent Engine and add it and the data store to a Gemini Enterprise app (see [GEMINI_ENTERPRISE.md](GEMINI_ENTERPRISE.md)). |
| Reconnects replay a summary, not the full session. | Use Live API session resumption handles for a seamless reconnect. |
| Sign-in is optional so the demo stays open. | Require sign-in (Workspace or the plant's SSO through OIDC) before any write in production. |

## 18. Code map

```
app/
  main.py        FastAPI app: pages, /ws, /api/plant, /api/chat, startup
  live.py        Gemini Live bridge, latency, barge-in handling, push-to-talk, reconnect with context
  memory.py      conversations per person or browser: the active one for a shift, past ones in History
  auth.py        optional Google sign-in (ID token verification)
  tools.py       tool declarations, ToolBox, confirm gate, verification
  consent.py     did the technician say yes? (word lists in 5 languages, then Gemini Flash-Lite)
  hedge.py       hedged model calls: race a duplicate when the first request is slow
  prompts.py     system prompt and greeting
  plant.py       assets, simulated readings and alarms, fuzzy machine lookup
  knowledge.py   Vertex AI Search over the plant corpus, local hybrid fallback, citations
  cmms.py        maintenance REST API (work orders, spares, permits)
  store.py       Firestore and SQLite storage
  textagent.py   typed questions (/api/chat) through Gemini Flash with read-only tools
engineer_agent/  the same read-only agent in ADK, with Vertex AI Search grounding, for Agent Engine / Gemini Enterprise
  guard.py       session, IP and daily limits, pause switch
  config.py      settings from environment variables
static/          technician app and supervisor board
data/            synthetic assets and work-order history; corpus/ manuals, SOPs, wiki, chats
eval/            test set, audio generation, live evaluation, report
cost_guard/      budget kill switch Cloud Function
scripts/         cost guard setup, deployment, corpus build and Vertex AI Search setup
tests/           offline tests
docs/            this guide, evaluation, costs, Gemini Enterprise notes
```
