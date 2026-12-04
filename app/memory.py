"""Conversation memory that survives a closed mic, a new session or a new device.

Keyed by the signed-in Google account ("g:<sub>") or, without sign-in, by a random id the
browser keeps ("d:<uuid>"). Holds a short rolling transcript, the last machine discussed,
records raised (work orders, permits) and drafts still waiting for a yes. Expires after a
shift (MEMORY_HOURS). The technician can clear it with "New conversation".
"""
import json
import re
import time

from . import config
from .store import get_store

COLL = "memory"
MAX_LINES = 16
_ID = re.compile(r"^[gd]:[A-Za-z0-9_-]{6,80}$")


def valid_uid(uid: str) -> bool:
    return bool(uid and _ID.match(uid))


def _doc_id(uid: str) -> str:
    return uid.replace(":", "_")


def empty() -> dict:
    return {"lines": [], "asset": None, "records": [], "drafts": {}, "updated": 0}


def load(uid: str) -> dict:
    if not valid_uid(uid):
        return empty()
    try:
        m = get_store().get(COLL, _doc_id(uid))
    except Exception:
        return empty()
    if not m or time.time() - m.get("updated", 0) > config.MEMORY_HOURS * 3600:
        return empty()
    base = empty()
    base.update(m)
    return base


def save(uid: str, mem: dict) -> None:
    if not valid_uid(uid):
        return
    mem["updated"] = time.time()
    mem["lines"] = mem["lines"][-MAX_LINES:]
    mem["records"] = mem["records"][-10:]
    try:
        get_store().put(COLL, _doc_id(uid), json.loads(json.dumps(mem, default=str)))
    except Exception:
        pass


def forget(uid: str) -> None:
    if valid_uid(uid):
        try:
            get_store().put(COLL, _doc_id(uid), empty())
        except Exception:
            pass


def add_line(mem: dict, role: str, text: str) -> None:
    if not text:
        return
    if mem["lines"] and mem["lines"][-1][0] == role:
        mem["lines"][-1][1] += text
    else:
        mem["lines"].append([role, text])
    mem["lines"] = mem["lines"][-MAX_LINES:]


def note_tool(mem: dict, name: str, result: dict) -> None:
    if not isinstance(result, dict) or result.get("error"):
        return
    if name == "get_asset_status" and result.get("asset_id"):
        mem["asset"] = {"id": result["asset_id"], "name": result.get("name")}
    if name == "confirm_action" and result.get("status") == "DONE":
        rec = result.get("record") or {}
        mem["records"].append({"id": rec.get("id"), "status": rec.get("status"),
                               "what": rec.get("action") or rec.get("work"), "asset_id": rec.get("asset_id")})
    short = json.dumps({k: v for k, v in result.items() if k not in ("instruction", "_ms")}, default=str)[:240]
    mem["lines"].append(["tool", f"{name} -> {short}"])
    mem["lines"] = mem["lines"][-MAX_LINES:]


def has_context(mem: dict) -> bool:
    return bool(mem["lines"] or mem["records"] or mem["drafts"])


def context_prompt(mem: dict, reason: str) -> str:
    """System note that puts earlier context into a new Live session."""
    mins = int((time.time() - mem.get("updated", time.time())) / 60)
    asset = mem["asset"]["name"] + f" ({mem['asset']['id']})" if mem.get("asset") else "not known yet"
    recs = ", ".join(f"{r['id']} {r['status']} ({r.get('what') or ''})" for r in mem["records"]) or "none"
    drafts = ", ".join(f"{k}: {v.get('read_back', v.get('kind'))}" for k, v in mem["drafts"].items()) or "none"
    convo = "\n".join(f"{r}: {t.strip()}" for r, t in mem["lines"] if t.strip())
    if reason == "reconnect":
        how = ("The voice connection dropped and was restored. Do not greet again and do not repeat your last answer. "
               "Continue the same conversation.")
    elif reason == "context":
        how = (f"This technician spoke with you {mins} minutes ago. Use this context to answer their next message "
               "directly. Do not greet or introduce yourself.")
    else:
        how = (f"This technician spoke with you {mins} minutes ago. Do not introduce yourself again. In one short "
               "sentence in their language, welcome them back and ask if they are still at the last machine, "
               "or mention the open draft if there is one.")
    return (f"[System note, not spoken by the technician] {how}\n"
            f"Last machine: {asset}.\nRecords already raised: {recs}.\n"
            f"Drafts still waiting for a yes (confirm only after a new yes): {drafts}.\n"
            f"Recent conversation:\n{convo}")
