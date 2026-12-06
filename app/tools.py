"""The agent's tools and the Confirm -> Execute -> Verify gate.

Nothing is written to the maintenance system until:
  1. the agent proposes an action (propose_work_order / propose_permit) and reads it back,
  2. the technician answers in a later turn, and what they said is a yes (checked server-side
     on the transcript by app/consent.py, not left to the model),
  3. the agent calls confirm_action, which POSTs to the maintenance API with the words of the yes,
  4. the record is read back from the API (verify) and the result is spoken.
"""
import datetime
import logging
import time
import uuid

import httpx

from . import config, consent, knowledge, plant

log = logging.getLogger("tools")


def _decl(name, description, props, required=()):
    return {"name": name, "description": description,
            "parameters": {"type": "OBJECT", "properties": props, "required": list(required)}}


S = {"type": "STRING"}
I = {"type": "INTEGER"}

DECLARATIONS = [
    _decl("get_asset_status",
          "Live readings, limits, active alarms and 6 hour trend for a machine. Use when the technician mentions a machine or a symptom.",
          {"asset": {**S, "description": "Asset id like KL2-IDF-01 or the machine name in English letters, e.g. 'kiln 2 id fan'"}}, ["asset"]),
    _decl("get_reading_history",
          "How a machine's readings behaved over the last few minutes (default 5, up to 60): for each reading the start and "
          "current value, typical value, range, trend (rising, falling, steady or spiking) and every time it went past its "
          "alarm limit. Use when the technician asks how a reading has been, whether it is going up, or about something "
          "that comes and goes (a trip, a surge, a noise), and before blaming a single reading for an intermittent problem.",
          {"asset": {**S, "description": "Asset id or machine name in English letters"},
           "minutes": {**I, "description": "How far back to look, 1 to 60 minutes (default 5)"}}, ["asset"]),
    _decl("search_knowledge",
          "Search manuals, SOPs, shift logs and past work orders. Always write the query in English even if the user spoke Telugu or Hindi.",
          {"query": {**S, "description": "English search query"}, "asset": {**S, "description": "optional asset id or name"}}, ["query"]),
    _decl("get_work_order_history", "Past work orders for a machine.",
          {"asset": {**S, "description": "Asset id or machine name in English letters"}}, ["asset"]),
    _decl("check_spare_stock", "Stock and location of a spare part.", {"part_no": {**S, "description": "e.g. 22220 E"}}, ["part_no"]),
    _decl("propose_work_order",
          "Draft a work order. Does NOT create it. Returns a read_back sentence you must say to the technician, then wait for yes or no.",
          {"asset": S, "problem": S, "action": S, "priority": {**S, "description": "P1 urgent, P2 this shift, P3 planned"},
           "spare_part": {**S, "description": "optional part number to reserve"}, "spare_qty": I,
           "language": {**S, "description": "language the technician is speaking, e.g. te, hi, en"}},
          ["asset", "problem", "action"]),
    _decl("propose_permit",
          "Draft a permit-to-work request for jobs that need isolation, lockout or a shutdown. Does NOT send it. Read it back and wait for yes.",
          {"asset": S, "work": S, "hazards": S}, ["asset", "work"]),
    _decl("confirm_action",
          "Execute a drafted action AFTER the technician clearly said yes (haan, avunu, sare, ok, yes). Never call it in the same turn as the proposal.",
          {"draft_id": S}, ["draft_id"]),
    _decl("cancel_action", "Drop a drafted action when the technician says no or wants a change.", {"draft_id": S}, ["draft_id"]),
]


class ToolBox:
    """One per conversation. Tracks drafts and user turns for the confirm gate."""

    def __init__(self, user_name: str = "", drafts: dict = None):
        self.user_turns = 0
        self.heard = {}  # user turn number -> what the technician said in it (transcript or typed)
        self.user_name = user_name
        # Drafts carried over from an earlier session still need a fresh yes in this one.
        self.drafts = {k: dict(v, turn=0) for k, v in (drafts or {}).items()}
        self.log = []
        self.conversation_id = ""
        # What the agent looked at in this conversation, attached to any record it raises (see _evidence).
        self.seen_sources = []     # documents, chats and tickets returned by search_knowledge, newest last
        self.seen_history = {}     # asset id -> past work order ids returned by get_work_order_history
        self.seen_trends = {}      # asset id -> summary returned by get_reading_history

    def note_user_turn(self):
        self.user_turns += 1

    def note_user_text(self, text: str):
        """Transcript pieces of the current user turn (speech-to-text arrives in chunks)."""
        if text:
            self.heard[self.user_turns] = (self.heard.get(self.user_turns, "") + " " + text).strip()

    def reply_after(self, turn: int) -> str:
        """The technician's latest words after the read-back was given in `turn`."""
        for t in range(self.user_turns, turn, -1):
            if self.heard.get(t):
                return self.heard[t]
        return ""

    async def run(self, name: str, args: dict) -> dict:
        t0 = time.perf_counter()
        try:
            fn = getattr(self, "_" + name)
            result = await fn(**(args or {}))
        except TypeError as e:
            result = {"error": f"bad arguments: {e}"}
        except AttributeError:
            result = {"error": f"unknown tool {name}"}
        except Exception as e:  # keep the voice loop alive
            result = {"error": str(e)}
        ms = round((time.perf_counter() - t0) * 1000)
        self.log.append({"tool": name, "args": args, "ms": ms, "ok": "error" not in result})
        if "error" not in result:
            self._note_evidence(name, result)
        return result | {"_ms": ms}

    # ---- evidence: why a record was raised ----
    def _note_evidence(self, name: str, result: dict):
        if name == "search_knowledge":
            for r in result.get("results", []):
                key = (r.get("source"), r.get("title"))
                self.seen_sources = [x for x in self.seen_sources if (x["source"], x["title"]) != key]
                self.seen_sources.append({"source": r.get("source", ""), "title": r.get("title", ""), "type": r.get("type", ""),
                                          "lang": r.get("lang", ""), "date": r.get("date", ""),
                                          "excerpt": " ".join((r.get("text") or "").split())[:240]})
            self.seen_sources = self.seen_sources[-12:]
        elif name == "get_work_order_history" and result.get("asset_id"):
            self.seen_history[result["asset_id"]] = [w["id"] for w in result.get("work_orders", [])][:6]
        elif name == "get_reading_history" and result.get("asset_id"):
            self.seen_trends[result["asset_id"]] = {k: result[k] for k in ("minutes", "summary", "tags") if k in result}

    def _evidence(self, asset_id: str) -> dict:
        """Snapshot of what the read-back rests on: readings now, what was looked up, and the trend if one was checked."""
        r = plant.readings(asset_id)
        ev = {"readings": {"at": r["timestamp"], "values": r["values"],
                           "alarms": [f"{a['tag']} {a['level']} ({a['value']} vs {a['limit']})" for a in r["active_alarms"]]},
              "sources": self.seen_sources[-6:], "past_work_orders": self.seen_history.get(asset_id, [])}
        if asset_id in self.seen_trends:
            ev["trend"] = self.seen_trends[asset_id]
        if self.conversation_id:
            ev["conversation_id"] = self.conversation_id
        return ev

    # ---- read tools ----
    async def _get_asset_status(self, asset: str):
        a = plant.find_asset(asset)
        if not a:
            return {"error": f"no machine matches '{asset}'", "known": [x["name"] for x in plant.assets().values()],
                    "hint": "Pick the closest machine from 'known' or ask the technician which machine."}
        return plant.readings(a["id"])

    async def _get_reading_history(self, asset: str, minutes: int = 5):
        a = plant.find_asset(asset)
        if not a:
            return {"error": f"no machine matches '{asset}'", "known": [x["name"] for x in plant.assets().values()],
                    "hint": "Pick the closest machine from 'known' or ask the technician which machine."}
        h = plant.history(a["id"], minutes or 5)
        # The agent gets the summary and a coarse 10-point series per reading; the page draws the full series.
        idx = [round(i * (len(h["t"]) - 1) / 9) for i in range(10)]
        return {"asset_id": h["asset_id"], "name": h["name"], "minutes": h["minutes"], "summary": h["summary"],
                "tags": {k: {kk: vv for kk, vv in v.items() if kk != "per_min"} for k, v in h["tags"].items()},
                "coarse_series": {k: [v[i] for i in idx] for k, v in h["series"].items()},
                "coarse_seconds_ago": [-h["t"][i] for i in idx], "source": h["source"],
                "note": "Describe the behaviour (rising, steady, spiking and how often) and what it suggests, citing numbers. "
                        "An intermittent problem can look normal in the current reading."}

    async def _search_knowledge(self, query: str, asset: str = ""):
        a = plant.find_asset(asset) if asset else None
        found = await knowledge.search(query, a["id"] if a else "")
        if not found["results"]:
            return found | {"note": "Nothing relevant in the manuals, SOPs, wiki, chats or work orders. "
                                    "Say so plainly; do not answer from general knowledge as if it were plant data."}
        return found | {"note": "Cite the source ids when you answer (for example 'manual section 6.3', 'work order 48213', "
                                "'the mechanical shift chat'). A chat in another language counts as a source too."}

    async def _get_work_order_history(self, asset: str):
        a = plant.find_asset(asset)
        if not a:
            return {"error": f"no machine matches '{asset}'", "known": [x["name"] for x in plant.assets().values()],
                    "hint": "Pick the closest machine from 'known' or ask the technician which machine."}
        # From the maintenance system itself, so a work order raised a minute ago shows up too.
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"{config.CMMS_BASE_URL}/work-orders", params={"asset_id": a["id"]})
        if r.status_code >= 400:
            return {"error": f"maintenance API error {r.status_code}"}
        keep = ("id", "problem", "cause", "action", "priority", "status", "downtime_h", "reserved")
        wos = [{k: w[k] for k in keep if w.get(k) is not None}
               | {"date": w.get("date") or datetime.date.fromtimestamp(w["created_at"]).isoformat()} for w in r.json()]
        return {"asset_id": a["id"], "work_orders": wos[:10], "source": "maintenance API"}

    async def _check_spare_stock(self, part_no: str):
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"{config.CMMS_BASE_URL}/spares/{part_no.strip()}")
        if r.status_code == 404:
            return {"error": f"part {part_no} not found"}
        sp = r.json()
        return sp | {"free": sp["qty"] - sp["reserved"]}

    # ---- confirm gate ----
    async def _propose_work_order(self, asset: str, problem: str, action: str, priority: str = "P2",
                                  spare_part: str = "", spare_qty: int = 0, language: str = ""):
        a = plant.find_asset(asset)
        if not a:
            return {"error": f"no machine matches '{asset}'"}
        draft_id = "D-" + uuid.uuid4().hex[:6]
        payload = {"asset_id": a["id"], "problem": problem, "action": action, "priority": priority or "P2",
                   "spare_part": spare_part or None, "spare_qty": int(spare_qty or 0), "language": language or None}
        spare = f", reserve {payload['spare_qty']} x {spare_part}" if spare_part and spare_qty else ""
        read_back = f"{payload['priority']} work order for {a['name']}: {action}{spare}. Shall I create it?"
        self.drafts[draft_id] = {"kind": "work_order", "payload": payload, "turn": self.user_turns, "read_back": read_back,
                                 "evidence": self._evidence(a["id"])}
        return {"draft_id": draft_id, "status": "DRAFT_NOT_CREATED",
                "read_back": read_back,
                "instruction": "Say the read_back in the technician's language and wait for their answer."}

    async def _propose_permit(self, asset: str, work: str, hazards: str = "HT motor, rotating equipment"):
        a = plant.find_asset(asset)
        if not a:
            return {"error": f"no machine matches '{asset}'"}
        draft_id = "D-" + uuid.uuid4().hex[:6]
        self.drafts[draft_id] = {"kind": "permit", "payload": {"asset_id": a["id"], "work": work, "hazards": hazards},
                                 "turn": self.user_turns, "evidence": self._evidence(a["id"]),
                                 "read_back": f"Permit request to the shift in-charge for {a['name']}: {work}. Send it?"}
        return {"draft_id": draft_id, "status": "DRAFT_NOT_SENT",
                "read_back": f"Permit request to the shift in-charge for {a['name']}: {work}. Send it?",
                "instruction": "Read back and wait. A person approves permits, not the agent."}

    async def _confirm_action(self, draft_id: str):
        d = self.drafts.get(draft_id)
        if not d:
            return {"error": "no such draft; propose the action first"}
        if self.user_turns <= d["turn"]:
            return {"error": "BLOCKED: the technician has not answered the read-back yet. Ask and wait for yes."}
        reply = self.reply_after(d["turn"])
        verdict = await consent.judge(d["read_back"], reply)
        if verdict == "no":
            return {"error": f"BLOCKED: the technician did not agree (they said: \"{reply}\"). "
                             "If they want a change, call cancel_action and propose again with it; "
                             "if they said no, call cancel_action; if they asked something, answer and ask again."}
        if verdict == "unclear":
            return {"error": f"BLOCKED: no clear yes (heard: \"{reply}\"). Ask them to say yes or no, then wait."}
        if verdict == "none":  # no transcript reached us (speech-to-text lagging); the turn check above still holds
            log.warning("confirming %s without a transcript of the reply", draft_id)
        headers = {"X-API-Key": config.CMMS_API_KEY}
        path = "work-orders" if d["kind"] == "work_order" else "permits"
        async with httpx.AsyncClient(timeout=15) as c:
            body = dict(d["payload"], requested_by=f"voice-agent for {self.user_name}" if self.user_name else "voice-agent",
                        confirmation=reply or None, evidence=d.get("evidence"))
            r = await c.post(f"{config.CMMS_BASE_URL}/{path}", json=body, headers=headers)
            if r.status_code >= 400:
                return {"error": f"maintenance API refused: {r.status_code} {r.text[:200]}"}
            created = r.json()
            # Verify: read the record back from the system of record before telling the user it is done.
            want = "OPEN" if d["kind"] == "work_order" else "PENDING_APPROVAL"
            v = await c.get(f"{config.CMMS_BASE_URL}/{path}/{created['id']}")
            verified = v.status_code == 200 and v.json().get("status") == want
        self.drafts.pop(draft_id, None)
        ev = created.pop("evidence", None) or {}
        created["evidence_attached"] = {"readings": len((ev.get("readings") or {}).get("values", {})),
                                        "sources": len(ev.get("sources", [])), "past_work_orders": len(ev.get("past_work_orders", [])),
                                        "trend": "trend" in ev}
        if not verified:
            return {"status": "UNVERIFIED", "verified": False, "record": created,
                    "say": f"{created['id']} was sent but I could not read it back. Please check the board."}
        return {"status": "DONE", "verified": True, "record": created,
                "say": f"Done. {created['id']} is {'created' if d['kind']=='work_order' else 'sent for approval'}."}

    async def _cancel_action(self, draft_id: str):
        self.drafts.pop(draft_id, None)
        return {"status": "CANCELLED"}
