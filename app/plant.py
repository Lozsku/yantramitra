"""Simulated live plant telemetry (stands in for a SCADA historian / BigQuery feed).

Readings move with time so every call returns fresh values. Kiln-2 ID fan carries a
developing DE bearing fault so the demo has a real problem to diagnose.
"""
import difflib
import json
import math
import os
import time

from . import config

with open(os.path.join(config.DATA_DIR, "assets.json")) as f:
    _ASSETS = {a["id"]: a for a in json.load(f)["assets"]}

_T0 = time.time()


def _wobble(seed: float, amp: float) -> float:
    t = time.time()
    return amp * (math.sin(t / 7.0 + seed) * 0.6 + math.sin(t / 2.3 + seed * 3) * 0.4)


def assets() -> dict:
    return _ASSETS


def find_asset(text: str):
    """Resolve an asset id from an id or a spoken name like 'kiln 2 id fan'."""
    if not text:
        return None
    t = text.strip().lower()
    for a in _ASSETS.values():
        if t == a["id"].lower():
            return a
    best, best_len = None, 0
    for a in _ASSETS.values():
        for alias in [a["name"].lower()] + a.get("aliases", []):
            if alias in t or t in alias:
                if len(alias) > best_len:
                    best, best_len = a, len(alias)
    if best:
        return best
    # Speech in plant noise garbles names ("ramul bhaag house fan" for "raw mill bag house fan"):
    # fall back to fuzzy matching on the letters, ignoring spaces.
    squash = lambda x: "".join(ch for ch in x.lower() if ch.isalnum())
    tq = squash(t)
    score, best = 0.0, None
    for a in _ASSETS.values():
        for alias in [a["name"]] + a.get("aliases", []):
            r = difflib.SequenceMatcher(None, tq, squash(alias)).ratio()
            if r > score:
                score, best = r, a
    return best if score >= 0.6 else None


def readings(asset_id: str) -> dict:
    a = _ASSETS.get(asset_id)
    if not a:
        return {"error": f"unknown asset {asset_id}"}
    mins = (time.time() - _T0) / 60.0
    if asset_id == "KL2-IDF-01":
        vib = min(7.0, 6.6 + 0.02 * mins) + _wobble(1, 0.15)
        de = min(86.0, 77.5 + 0.05 * mins) + _wobble(2, 0.3)
        values = {"vibration_mm_s": round(vib, 2), "de_bearing_temp_c": round(de, 1),
                  "nde_bearing_temp_c": round(58 + _wobble(3, 0.4), 1), "motor_current_a": round(212 + _wobble(4, 3), 1)}
        trend_6h = {"vibration_mm_s": [3.9, 4.6, 5.3, 5.9, 6.4, round(vib, 2)], "de_bearing_temp_c": [64, 67, 70, 73, 76, round(de, 1)]}
    elif "pressure_bar" in a["limits"]:
        values = {"pressure_bar": round(2.2 + _wobble(5, 0.05), 2), "oil_temp_c": round(48 + _wobble(6, 0.5), 1),
                  "filter_dp_bar": round(0.45 + _wobble(10, 0.03), 2)}  # pressure drop across the duplex filter
        trend_6h = {}
    else:
        values = {"vibration_mm_s": round(2.1 + _wobble(7, 0.2), 2), "de_bearing_temp_c": round(61 + _wobble(8, 0.5), 1),
                  "nde_bearing_temp_c": round(57 + _wobble(9, 0.5), 1)}
        trend_6h = {}
    alarms = []
    for k, v in values.items():
        lim = a["limits"].get(k)
        if not lim:
            continue
        if "trip" in lim and v >= lim["trip"]:
            alarms.append({"tag": k, "level": "TRIP", "value": v, "limit": lim["trip"]})
        elif "alarm" in lim and v >= lim["alarm"]:
            alarms.append({"tag": k, "level": "HIGH", "value": v, "limit": lim["alarm"]})
        elif "alarm_low" in lim and v <= lim["alarm_low"]:
            alarms.append({"tag": k, "level": "LOW", "value": v, "limit": lim["alarm_low"]})
    return {"asset_id": asset_id, "name": a["name"], "area": a.get("area"), "values": values, "limits": a["limits"],
            "active_alarms": alarms, "trend_last_6h": trend_6h, "source": "plant historian (simulated)",
            "timestamp": int(time.time())}
