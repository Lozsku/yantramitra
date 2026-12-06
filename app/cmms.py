"""YantraMitra Maintenance API: a live REST service for work orders, spares and permits.

It is a real, persistent API (Firestore on Cloud Run), not an in-process mock. The voice
agent talks to it over HTTP through CMMS_BASE_URL, so swapping in an SAP PM or Maximo
adapter later is a config change. Supervisors use /board to watch and approve.
"""
import datetime
import hmac
import json
import os
import time
from typing import Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from . import auth, config
from .store import get_store

router = APIRouter(prefix="/api/cmms", tags=["maintenance-api"])


def _check_key(key: Optional[str]):
    if key != config.CMMS_API_KEY:
        raise HTTPException(status_code=401, detail="bad or missing X-API-Key")


def seed_if_empty():
    st = get_store()
    with open(os.path.join(config.DATA_DIR, "history.json")) as f:
        data = json.load(f)
    if not st.list("spares"):
        for sp in data["spares"]:
            st.put("spares", sp["part_no"], sp)
    if st.get("counters", "ids") is None:
        st.put("counters", "ids", {"wo": 51876, "ptw": 1191})
    # Past work orders live in the system of record too, so history and new work orders come from one place.
    for wo in data["work_orders"]:
        if st.get("work_orders", wo["id"]) is None:
            ts = datetime.datetime.fromisoformat(wo["date"]).replace(tzinfo=datetime.timezone.utc).timestamp()
            st.put("work_orders", wo["id"], {**wo, "status": wo["status"].upper(), "priority": wo.get("priority", "P2"),
                                             "requested_by": "history import", "language": None, "reserved": None,
                                             "created_at": ts})


_seeded = False


def _ensure_seeded():
    global _seeded
    if not _seeded:
        seed_if_empty()
        _seeded = True


def _next(kind: str) -> int:
    return int(get_store().incr("counters", "ids", kind, 1))


class WorkOrderIn(BaseModel):
    asset_id: str
    problem: str
    action: str
    priority: str = "P2"
    spare_part: Optional[str] = None
    spare_qty: int = 0
    requested_by: str = "voice-agent"
    language: Optional[str] = None
    evidence: list = []
    confirmation: Optional[str] = None
    # What the agent based the record on: readings at the time, sources cited, past work orders, trend checked.
    evidence: Optional[dict] = None  # the technician's words that approved the read-back


class PermitIn(BaseModel):
    asset_id: str
    work: str
    hazards: str = "HT motor, rotating equipment"
    work_order_id: Optional[str] = None
    requested_by: str = "voice-agent"
    confirmation: Optional[str] = None
    # What the agent based the record on: readings at the time, sources cited, past work orders, trend checked.
    evidence: Optional[dict] = None


@router.get("/work-orders")
def list_work_orders(asset_id: Optional[str] = None):
    _ensure_seeded()
    wos = get_store().list("work_orders")
    if asset_id:
        wos = [w for w in wos if w.get("asset_id") == asset_id]
    return sorted(wos, key=lambda w: -w["created_at"])


@router.get("/work-orders/{wo_id}")
def get_work_order(wo_id: str):
    wo = get_store().get("work_orders", wo_id)
    if not wo:
        raise HTTPException(404, "work order not found")
    return wo


@router.post("/work-orders", status_code=201)
def create_work_order(body: WorkOrderIn, x_api_key: Optional[str] = Header(None)):
    _check_key(x_api_key)
    _ensure_seeded()
    st = get_store()
    reserved = None
    if body.spare_part and body.spare_qty > 0:
        sp = st.get("spares", body.spare_part)
        if not sp:
            raise HTTPException(400, f"unknown part {body.spare_part}")
        if sp["qty"] - sp["reserved"] < body.spare_qty:
            raise HTTPException(409, f"not enough stock for {body.spare_part}")
        sp["reserved"] += body.spare_qty
        st.put("spares", body.spare_part, sp)
        reserved = {"part_no": sp["part_no"], "qty": body.spare_qty, "store": sp["store"], "free_after": sp["qty"] - sp["reserved"]}
    wo_id = f"WO-{_next('wo')}"
    wo = {"id": wo_id, **body.model_dump(), "status": "OPEN", "reserved": reserved, "created_at": time.time()}
    st.put("work_orders", wo_id, wo)
    return wo


@router.patch("/work-orders/{wo_id}")
def update_work_order(wo_id: str, status: str, x_api_key: Optional[str] = Header(None)):
    _check_key(x_api_key)
    wo = get_work_order(wo_id)
    wo["status"] = status
    get_store().put("work_orders", wo_id, wo)
    return wo


@router.get("/spares")
def list_spares():
    _ensure_seeded()
    return get_store().list("spares")


@router.get("/spares/{part_no}")
def get_spare(part_no: str):
    _ensure_seeded()
    sp = get_store().get("spares", part_no)
    if not sp:
        raise HTTPException(404, "part not found")
    return sp


@router.get("/permits")
def list_permits():
    return sorted(get_store().list("permits"), key=lambda p: -p["created_at"])


@router.post("/permits", status_code=201)
def request_permit(body: PermitIn, x_api_key: Optional[str] = Header(None)):
    _check_key(x_api_key)
    _ensure_seeded()
    ptw_id = f"PTW-{_next('ptw')}"
    p = {"id": ptw_id, **body.model_dump(), "status": "PENDING_APPROVAL", "created_at": time.time()}
    get_store().put("permits", ptw_id, p)
    return p


@router.get("/permits/{ptw_id}")
def get_permit(ptw_id: str):
    p = get_store().get("permits", ptw_id)
    if not p:
        raise HTTPException(404, "permit not found")
    return p


def _supervisor(authorization: Optional[str], pin: Optional[str]) -> str:
    """Name of the person approving, or 401/403. The agent's API key is deliberately not accepted here."""
    if authorization and authorization.lower().startswith("bearer "):
        user = auth.verify(authorization.split(" ", 1)[1].strip())
        if not user:
            raise HTTPException(401, "sign-in not valid")
        if not user.get("email_verified") or (user.get("email") or "").lower() not in config.SUPERVISOR_EMAILS:
            raise HTTPException(403, f"{user.get('email')} is not a shift in-charge")
        return f"{user['name']} ({user['email']})"
    if pin and config.SUPERVISOR_PIN and hmac.compare_digest(pin.encode(), config.SUPERVISOR_PIN.encode()):
        return "shift in-charge (PIN)"
    raise HTTPException(401, "only a shift in-charge can approve: sign in or enter the supervisor PIN")


@router.post("/permits/{ptw_id}/approve")
def approve_permit(ptw_id: str, authorization: Optional[str] = Header(None),
                   x_supervisor_pin: Optional[str] = Header(None)):
    """Called from the supervisor board. A person approves; the agent cannot."""
    approver = _supervisor(authorization, x_supervisor_pin)
    p = get_permit(ptw_id)
    if p["status"] != "PENDING_APPROVAL":
        raise HTTPException(409, f"permit is {p['status']}")
    p["status"] = "APPROVED"
    p["approved_by"] = approver
    p["approved_at"] = time.time()
    get_store().put("permits", ptw_id, p)
    return p
