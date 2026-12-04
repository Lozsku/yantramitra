"""Usage limits that keep the public demo inside the credit budget."""
import time
from collections import defaultdict, deque

from . import config
from .store import get_store

_active = 0
_per_ip = defaultdict(deque)


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def minutes_used_today() -> float:
    doc = get_store().get("usage", _today()) or {}
    return float(doc.get("voice_minutes", 0))


def try_start(ip: str):
    """Returns (ok, reason). Call finish() when the session ends."""
    global _active
    if not config.SERVICE_ENABLED:
        return False, "The demo is paused by the owner."
    if _active >= config.MAX_CONCURRENT_SESSIONS:
        return False, "Too many people are talking to YantraMitra right now. Please try again in a minute."
    if minutes_used_today() >= config.DAILY_VOICE_MINUTES:
        return False, "Today's demo voice minutes are used up. Please try again tomorrow."
    q = _per_ip[ip]
    now = time.time()
    while q and now - q[0] > 3600:
        q.popleft()
    if len(q) >= config.MAX_SESSIONS_PER_IP_HOUR:
        return False, "Session limit reached for this hour."
    q.append(now)
    _active += 1
    return True, ""


def finish(seconds: float):
    global _active
    _active = max(0, _active - 1)
    try:
        get_store().incr("usage", _today(), "voice_minutes", round(seconds / 60.0, 2))
    except Exception:
        pass


def status() -> dict:
    return {"active_sessions": _active, "voice_minutes_today": minutes_used_today(),
            "daily_cap_minutes": config.DAILY_VOICE_MINUTES, "max_session_seconds": config.MAX_SESSION_SECONDS}
