# Gemini Enterprise integration

Status in this prototype: **designed, not yet switched on.** The voice agent runs on Gemini Live API + Vertex AI today.
Gemini Enterprise needs a Gemini Enterprise subscription on the organisation, which this prototype project does not have yet.

## How it plugs in

1. **Knowledge**: replace `knowledge.search()` with a query to Gemini Enterprise data stores connected to the plant's SharePoint / Google Drive (manuals, SOPs) and ServiceNow / Jira (tickets). Gemini Enterprise applies each user's document permissions and returns cited passages, which is the same shape the tool already returns (`source`, `title`, `text`).
2. **Engineer door**: deploy `app/textagent.py` (read-only tools) as an agent on Vertex AI Agent Engine and register it in Gemini Enterprise, so engineers ask the same agent by text from the Gemini Enterprise app.
3. **Voice door** stays on Cloud Run, because the Live API needs a streaming WebSocket.

Both doors use the same tools and the same maintenance API, so the audit trail is shared.
