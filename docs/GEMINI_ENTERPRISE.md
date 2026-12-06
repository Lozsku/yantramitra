# Gemini Enterprise integration

YantraMitra has two doors onto one body of plant knowledge:

* **Voice door** for technicians on the floor: the Gemini Live agent on Cloud Run (`/ws`). It stays on Cloud Run because the Live API needs a streaming WebSocket and the spoken confirm gate lives there.
* **Typed door** for engineers: the same read-only tools as an ADK agent (`engineer_agent/`), built to run on Vertex AI Agent Engine and be added to a Gemini Enterprise app.

Both answer from the same Vertex AI Search data store and the same maintenance API, so the audit trail is shared.

## What is live now

| Piece | Status | Where |
|---|---|---|
| Plant documents in Vertex AI Search | **Live.** 19 documents (manuals and SOPs as PDF; wiki, Telugu and Hindi shift chats, tickets as HTML), layout parser, 200-token chunks | data store `yantramitra-docs`, search app `yantramitra-plant-search` (global) |
| Voice agent searching it | **Live.** `search_knowledge` queries the search app; local index only as a fallback | `app/knowledge.py` |
| Typed answers at `/api/chat` | **Live.** Gemini Flash with the read-only tools | `app/textagent.py` |
| ADK engineer agent | **Built and tested locally.** Vertex AI Search grounding (`VertexAiSearchTool`) plus live readings, reading history (trend over the last minutes), work order history and spare stock from the YantraMitra API | `engineer_agent/yantramitra_engineer/agent.py` |
| Agent Engine deployment | Script ready, not deployed (Agent Engine bills for running vCPU and memory) | `engineer_agent/deploy.py` |
| Gemini Enterprise app | Not set up: needs a Gemini Enterprise subscription or trial on the account | Google Cloud console → Gemini Enterprise |

The ADK agent answering *"Kiln ID fan DE bearing temperature is climbing. What's going on and was it greased recently?"* (Gemini 3.5 Flash, about 20 s, tested on 5 December 2026) called live status, history, the document search and stock. It answered that the bearing has not been greased since the nipple jammed on 28 November. It quoted the **Telugu** chat with an English translation, the live temperature and vibration trend, the wiki root cause from November 2025, and the open work orders. Asked in Hindi whether STR-40 is in stock, it answered in Hindi from the stock API and the spares wiki (none in stock, PR-77310, expected 8 December).

## Switching on Gemini Enterprise

1. **Deploy the agent to Agent Engine.**
   ```bash
   pip install -r engineer_agent/requirements.txt "google-cloud-aiplatform[agent_engines]"
   PROJECT_ID=yantramitra-516713 python engineer_agent/deploy.py
   ```
   It prints the Agent Engine resource name. Delete it later with `python engineer_agent/deploy.py --delete <resource name>`.
2. **Create a Gemini Enterprise app** in the console (Gemini Enterprise → Apps → Create) and connect the data store `yantramitra-docs`, so engineers can also search the plant documents directly.
3. **Add the agent** to the app (Agents → Add agent → custom agent via Agent Engine, with the resource name from step 1).
4. In a real plant, replace the uploaded files with Gemini Enterprise connectors to the plant's SharePoint or Google Drive (manuals, SOPs), ServiceNow or Jira (tickets) and the shift chat export. Gemini Enterprise then applies each user's document permissions. The voice agent keeps working unchanged, because it reads the same data store through the same API.

## Why writes stay in the voice door

The engineer agent is read-only on purpose. Work orders and permits are raised by voice, where the technician hears a read-back and must say yes. That yes is checked in code on the transcript, and the exact words are stored on the record. A permit is then approved by a shift in-charge on the supervisor board, never by an agent.
