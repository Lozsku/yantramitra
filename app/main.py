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


@app.get("/api/config")
def client_config():
    return {"google_client_id": config.GOOGLE_CLIENT_ID or None, "memory_hours": config.MEMORY_HOURS}


class ForgetIn(BaseModel):
    device: str = ""
    id_token: str = ""


@app.post("/api/memory/forget")
def forget(body: ForgetIn):
    """'New conversation': clear what the agent remembers for this person (or this browser)."""
    user = auth.verify(body.id_token)
    uid = user["uid"] if user else "d:" + body.device[:80]
    memory.forget(uid)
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
