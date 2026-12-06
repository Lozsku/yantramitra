import logging
import os

from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, cmms, config, guard, memory, plant
from .live import run_session

logging.basicConfig(level=logging.INFO)
STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")

app = FastAPI(title="YantraMitra", description="Voice maintenance co-pilot on Gemini Live API")
app.include_router(cmms.router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.on_event("startup")
def _startup():
    # Never block startup on storage: IAM grants can take a minute to propagate on a fresh project.
    try:
        cmms.seed_if_empty()
    except Exception as e:  # seeded lazily on first API call instead
        logging.getLogger("startup").warning("seed deferred: %s", e)


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/board")
def board():
    return FileResponse(os.path.join(STATIC, "board.html"))


@app.get("/privacy")
def privacy():
    return FileResponse(os.path.join(STATIC, "privacy.html"))


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/status")
def status():
    return guard.status() | {"live_model": config.LIVE_MODEL, "enabled": config.SERVICE_ENABLED}


@app.get("/api/plant")
def plant_overview():
    return [plant.readings(a) for a in plant.assets()]


@app.get("/api/plant/{asset}")
def plant_asset(asset: str):
    """Readings for a machine id (KL2-IDF-01) or a spoken / typed name ("kiln 2 id fan")."""
    a = plant.find_asset(asset)
    if not a:
        return JSONResponse({"error": f"no machine matches '{asset}'",
                             "known": [f"{x['id']} {x['name']}" for x in plant.assets().values()]}, status_code=404)
    return plant.readings(a["id"])


@app.get("/api/plant/{asset}/history")
def plant_asset_history(asset: str, minutes: float = 5):
    """The last `minutes` (1 to 60) of every reading of a machine, with a summary per reading."""
    a = plant.find_asset(asset)
    if not a:
        return JSONResponse({"error": f"no machine matches '{asset}'"}, status_code=404)
    return plant.history(a["id"], minutes)


@app.get("/api/config")
def client_config():
    from .tools import DECLARATIONS
    return {"google_client_id": config.GOOGLE_CLIENT_ID or None, "memory_hours": config.MEMORY_HOURS,
            "tools": [d["name"] for d in DECLARATIONS]}


class WhoIn(BaseModel):
    """Who is asking: the signed-in Google account, otherwise the random id this browser keeps.
    Sent in the body, never the URL, so the token stays out of logs."""
    device: str = ""
    id_token: str = ""
    id: str = ""


def _uid(body: WhoIn) -> str:
    user = auth.verify(body.id_token)
    return user["uid"] if user else "d:" + body.device[:80]


@app.post("/api/memory/forget")
def forget(body: WhoIn):
    """'New conversation': the next session starts fresh. The old one stays in the history list."""
    memory.forget(_uid(body))
    return {"ok": True}


def _public(conv: dict) -> dict:
    return {k: conv[k] for k in ("id", "title", "started", "updated", "lines", "asset", "assets", "records")} | {
        "drafts": [{"id": k, "read_back": v.get("read_back")} for k, v in conv["drafts"].items()]}


@app.post("/api/conversations")
def conversations(body: WhoIn):
    """Past conversations, newest first, plus the active one in full so the page can show it on load."""
    uid = _uid(body)
    h = memory.history(uid)
    active = memory.get(uid, h["active"]) if h["active"] else None
    return h | {"current": _public(active) if active else None,
                "keep_days": config.HISTORY_DAYS, "memory_hours": config.MEMORY_HOURS}


@app.post("/api/conversations/get")
def conversation_get(body: WhoIn):
    conv = memory.get(_uid(body), body.id)
    return _public(conv) if conv else JSONResponse({"error": "no such conversation"}, status_code=404)


@app.post("/api/conversations/resume")
def conversation_resume(body: WhoIn):
    """Continue an earlier conversation: the next voice or typed session picks it up."""
    conv = memory.resume(_uid(body), body.id)
    return _public(conv) if conv else JSONResponse({"error": "no such conversation"}, status_code=404)


@app.post("/api/conversations/delete")
def conversation_delete(body: WhoIn):
    if not memory.delete(_uid(body), body.id):
        return JSONResponse({"error": "no such conversation"}, status_code=404)
    return {"ok": True}


class ChatIn(BaseModel):
    message: str


@app.post("/api/chat")
async def chat(body: ChatIn):
    """Text door for engineers (the same tools the voice agent uses). Read-only: no confirm_action here."""
    from .textagent import answer
    return JSONResponse(await answer(body.message))


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    ip = ws.headers.get("x-forwarded-for", ws.client.host if ws.client else "?").split(",")[0].strip()
    await run_session(ws, ip)
