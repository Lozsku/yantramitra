"""Conversations that survive a closed mic, a new session, a new device and "New conversation".

Keyed by the signed-in Google account ("g:<sub>") or, without sign-in, by a random id the
browser keeps ("d:<uuid>"). Two kinds of record:

  memory/<person>                  the person's index: which conversation is active, and a short
                                   entry per past conversation (title, machines, records, times)
  conversations/<person>__<id>     one conversation: full transcript (with tool calls and machine
                                   switches), last machine, records raised, drafts waiting for a yes

The active conversation is picked up again by the next session for one shift (MEMORY_HOURS).
"New conversation" starts a fresh one; the old one stays in the history list for HISTORY_DAYS
(at most MAX_CONVERSATIONS), where the technician can read it, continue it or delete it.
"""
import json
import re
import time
import uuid

from . import config
from .store import get_store

COLL = "memory"
CONV = "conversations"
MAX_LINES = 16     # lines of earlier conversation given to Gemini when a session (re)starts
MAX_STORED = 300   # lines kept per conversation for reading back
_ID = re.compile(r"^[gd]:[A-Za-z0-9_-]{6,80}$")
_CID = re.compile(r"^c[0-9a-f]{12}$")


def valid_uid(uid: str) -> bool:
    return bool(uid and _ID.match(uid))


def valid_cid(cid: str) -> bool:
    return bool(cid and _CID.match(cid))


def _doc_id(uid: str) -> str:
    return uid.replace(":", "_")


def _conv_doc(uid: str, cid: str) -> str:
    return f"{_doc_id(uid)}__{cid}"


def empty() -> dict:
    now = time.time()
    return {"id": "c" + uuid.uuid4().hex[:12], "title": "", "started": now, "updated": 0,
            "lines": [], "asset": None, "assets": [], "records": [], "drafts": {}}


def _normalize(conv: dict) -> dict:
    base = empty()
    base.update(conv)
    # Lines are [role, text, time] (+ asset id for machine switches); older memory had [role, text].
    base["lines"] = [list(l) + [base.get("updated", 0)] if len(l) == 2 else list(l) for l in base["lines"]]
    return base


def _get(coll, doc):
    try:
        return get_store().get(coll, doc)
    except Exception:
        return None


def _put(coll, doc, body):
    try:
        get_store().put(coll, doc, json.loads(json.dumps(body, default=str)))
    except Exception:
        pass


def _index(uid: str) -> dict:
    idx = _get(COLL, _doc_id(uid)) or {}
    if "lines" in idx:
        # Memory saved before conversations were kept: turn it into the first conversation.
        conv = _normalize(idx)
        idx = {"active": conv["id"], "reset": 0, "items": []}
        if has_context(conv):
            _put(CONV, _conv_doc(uid, conv["id"]), conv)
            idx["items"] = [_entry(conv)]
        _put(COLL, _doc_id(uid), idx)
    idx.setdefault("active", None)
    idx.setdefault("reset", 0)
    idx.setdefault("items", [])
    return idx


def _fresh(ts: float) -> bool:
    return time.time() - (ts or 0) <= config.MEMORY_HOURS * 3600


def _title(conv: dict) -> str:
    first = next((l[1].strip() for l in conv["lines"] if l[0] == "user" and l[1].strip()), "")
    return (first[:70] + "…") if len(first) > 70 else first


def _entry(conv: dict) -> dict:
    last = next((l[1].strip() for l in reversed(conv["lines"]) if l[0] == "agent" and l[1].strip()), "")
    return {"id": conv["id"], "title": conv.get("title") or _title(conv) or "Conversation",
            "started": conv["started"], "updated": conv["updated"], "assets": conv["assets"][-6:],
            "records": [r["id"] for r in conv["records"] if r.get("id")][-6:],
            "turns": sum(1 for l in conv["lines"] if l[0] == "user"), "last": last[:140]}


def _prune(uid: str, items: list) -> list:
    keep, cutoff = [], time.time() - config.HISTORY_DAYS * 86400
    for it in sorted(items, key=lambda x: x.get("updated", 0), reverse=True):
        if len(keep) < config.MAX_CONVERSATIONS and it.get("updated", 0) >= cutoff:
            keep.append(it)
        else:
            try:
                get_store().delete(CONV, _conv_doc(uid, it["id"]))
            except Exception:
                pass
    return keep


def load(uid: str) -> dict:
    """The person's active conversation if it was used this shift, otherwise a new one."""
    if not valid_uid(uid):
        return empty()
    idx = _index(uid)
    if idx["active"]:
        conv = _get(CONV, _conv_doc(uid, idx["active"]))
        if conv and _fresh(conv.get("updated")):
            return _normalize(conv)
    return empty()


def save(uid: str, mem: dict) -> None:
    if not valid_uid(uid) or not has_context(mem):
        return
    mem["updated"] = time.time()
    mem["lines"] = mem["lines"][-MAX_STORED:]
    mem["records"] = mem["records"][-20:]
    if not mem.get("title"):
        mem["title"] = _title(mem)
    _put(CONV, _conv_doc(uid, mem["id"]), mem)
    if not any(l[0] == "user" for l in mem["lines"]):
        return  # a greeting alone is not worth a place in the history list
    idx = _index(uid)
    if idx["active"] != mem["id"]:
        # Become the active conversation, unless the technician started or picked another one meanwhile.
        current = next((it for it in idx["items"] if it["id"] == idx["active"]), None)
        if mem["started"] > idx["reset"] and (current is None or not _fresh(current.get("updated"))):
            idx["active"] = mem["id"]
    idx["items"] = _prune(uid, [it for it in idx["items"] if it["id"] != mem["id"]] + [_entry(mem)])
    _put(COLL, _doc_id(uid), idx)


def forget(uid: str) -> None:
    """'New conversation': the next session starts fresh. The old conversation stays in the history."""
    if valid_uid(uid):
        idx = _index(uid)
        idx.update(active=None, reset=time.time())
        _put(COLL, _doc_id(uid), idx)


def history(uid: str) -> dict:
    if not valid_uid(uid):
        return {"active": None, "items": []}
    idx = _index(uid)
    items = [it for it in idx["items"] if it.get("updated", 0) >= time.time() - config.HISTORY_DAYS * 86400]
    active = idx["active"]
    current = next((it for it in items if it["id"] == active), None)
    if not current or not _fresh(current.get("updated")):
        active = None
    return {"active": active, "items": sorted(items, key=lambda x: x.get("updated", 0), reverse=True)}


def get(uid: str, cid: str):
    if not (valid_uid(uid) and valid_cid(cid)):
        return None
    if not any(it["id"] == cid for it in _index(uid)["items"]):
        return None
    conv = _get(CONV, _conv_doc(uid, cid))
    return _normalize(conv) if conv else None


def resume(uid: str, cid: str):
    """Make an earlier conversation the active one, so the next session continues it."""
    conv = get(uid, cid)
    if not conv:
        return None
    if not _fresh(conv["updated"]):
        conv["drafts"] = {}  # an unanswered draft from another shift is stale: propose again if still needed
    conv["updated"] = time.time()
    _put(CONV, _conv_doc(uid, cid), conv)
    idx = _index(uid)
    idx["active"] = cid
    idx["items"] = [it if it["id"] != cid else _entry(conv) for it in idx["items"]]
    _put(COLL, _doc_id(uid), idx)
    return conv


def delete(uid: str, cid: str) -> bool:
    if not (valid_uid(uid) and valid_cid(cid)):
        return False
    idx = _index(uid)
    if not any(it["id"] == cid for it in idx["items"]):
        return False
    try:
        get_store().delete(CONV, _conv_doc(uid, cid))
    except Exception:
        pass
    idx["items"] = [it for it in idx["items"] if it["id"] != cid]
    if idx["active"] == cid:
        idx.update(active=None, reset=time.time())
    _put(COLL, _doc_id(uid), idx)
    return True


def add_line(mem: dict, role: str, text: str) -> None:
    if not text:
        return
    if mem["lines"] and mem["lines"][-1][0] == role:
        mem["lines"][-1][1] += text
    else:
        mem["lines"].append([role, text, int(time.time())])
    mem["lines"] = mem["lines"][-MAX_STORED:]


def note_tool(mem: dict, name: str, result: dict) -> None:
    if not isinstance(result, dict) or result.get("error"):
        return
    if name == "confirm_action" and result.get("status") == "DONE":
        rec = result.get("record") or {}
        mem["records"].append({"id": rec.get("id"), "status": rec.get("status"),
                               "what": rec.get("action") or rec.get("work"), "asset_id": rec.get("asset_id")})
    short = json.dumps({k: v for k, v in result.items() if k not in ("instruction", "_ms")}, default=str)[:240]
    mem["lines"].append(["tool", f"{name} -> {short}", int(time.time())])
    mem["lines"] = mem["lines"][-MAX_STORED:]


def note_focus(mem: dict, asset_id: str, name: str):
    """The conversation moved to another machine. Returns the machine it left (or None)."""
    prev = mem.get("asset")
    if prev and prev.get("id") == asset_id:
        return False
    mem["asset"] = {"id": asset_id, "name": name}
    if asset_id in mem["assets"]:
        mem["assets"].remove(asset_id)
    mem["assets"].append(asset_id)
    mem["lines"].append(["focus", f"{name} ({asset_id})", int(time.time()), asset_id])
    mem["lines"] = mem["lines"][-MAX_STORED:]
    return prev


def has_context(mem: dict) -> bool:
    return bool(mem["lines"] or mem["records"] or mem["drafts"])


def _ago(ts: float) -> str:
    s = max(0, time.time() - (ts or time.time()))
    if s < 3600:
        return f"{int(s // 60)} minutes ago"
    if s < 2 * 86400:
        return f"{int(s // 3600)} hours ago"
    return f"{int(s // 86400)} days ago"


def context_prompt(mem: dict, reason: str) -> str:
    """System note that puts earlier context into a new Live session."""
    when = _ago(mem.get("updated"))
    asset = mem["asset"]["name"] + f" ({mem['asset']['id']})" if mem.get("asset") else "not known yet"
    recs = ", ".join(f"{r['id']} {r['status']} ({r.get('what') or ''})" for r in mem["records"]) or "none"
    drafts = ", ".join(f"{k}: {v.get('read_back', v.get('kind'))}" for k, v in mem["drafts"].items()) or "none"
    convo = "\n".join(("(moved to " + l[1] + ")") if l[0] == "focus" else f"{l[0]}: {l[1].strip()}"
                      for l in mem["lines"][-MAX_LINES:] if l[1].strip())
    if reason == "reconnect":
        how = ("The voice connection dropped and was restored. Do not greet again and do not repeat your last answer. "
               "Continue the same conversation.")
    elif reason == "context":
        how = (f"This technician spoke with you {when}. Use this context to answer their next message "
               "directly. Do not greet or introduce yourself.")
    else:
        how = (f"This technician spoke with you {when}. Do not introduce yourself again. In one short "
               "sentence in their language, welcome them back and ask if they are still at the last machine, "
               "or mention the open draft if there is one. Machine readings may have changed since then: "
               "check them again before relying on old numbers.")
    return (f"[System note, not spoken by the technician] {how}\n"
            f"Last machine: {asset}.\nRecords already raised: {recs}.\n"
            f"Drafts still waiting for a yes (confirm only after a new yes): {drafts}.\n"
            f"Recent conversation:\n{convo}")
