"""Simulated live plant telemetry (stands in for a SCADA historian / BigQuery feed).

Every reading is a function of time, so the "historian" can be asked for any moment: the
current value, or the last few minutes for a trend. Two machines carry a problem to diagnose:

  Kiln-2 ID fan  a developing DE bearing fault: vibration and DE bearing temperature creep up.
  Cooler fan 3   an intermittent one: the damper actuator still hunts after its calibration on
                 2 Dec (see the Hindi electrical chat), so motor current surges past its alarm for
                 about 10 s every 2.5 min. The current reading is usually normal; the trend is not.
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
NAMES = {"vibration_mm_s": "vibration (mm/s)", "de_bearing_temp_c": "DE bearing temperature (C)",
         "nde_bearing_temp_c": "NDE bearing temperature (C)", "motor_current_a": "motor current (A)",
         "pressure_bar": "lube oil pressure (bar)", "oil_temp_c": "oil temperature (C)",
         "filter_dp_bar": "filter differential pressure (bar)"}
SURGE_EVERY_S, SURGE_LEN_S = 150, 10


def _wobble(seed: float, amp: float, t: float) -> float:
    return amp * (math.sin(t / 7.0 + seed) * 0.6 + math.sin(t / 2.3 + seed * 3) * 0.4)


def _surge(t: float) -> float:
    """0 most of the time, a smooth 0..1..0 bump for SURGE_LEN_S seconds every SURGE_EVERY_S."""
    ph = t % SURGE_EVERY_S
    return math.sin(math.pi * ph / SURGE_LEN_S) ** 2 if ph < SURGE_LEN_S else 0.0


def values_at(asset_id: str, t: float) -> dict:
    mins = (t - _T0) / 60.0
    a = _ASSETS[asset_id]
    if asset_id == "KL2-IDF-01":
        return {"vibration_mm_s": round(min(7.0, 6.6 + 0.02 * mins) + _wobble(1, 0.15, t), 2),
                "de_bearing_temp_c": round(min(86.0, 77.5 + 0.05 * mins) + _wobble(2, 0.3, t), 1),
                "nde_bearing_temp_c": round(58 + _wobble(3, 0.4, t), 1),
                "motor_current_a": round(212 + _wobble(4, 3, t), 1)}
    if "pressure_bar" in a["limits"]:
        return {"pressure_bar": round(2.2 + _wobble(5, 0.05, t), 2), "oil_temp_c": round(48 + _wobble(6, 0.5, t), 1),
                "filter_dp_bar": round(0.45 + _wobble(10, 0.03, t), 2)}  # pressure drop across the duplex filter
    v = {"vibration_mm_s": round(2.1 + _wobble(7, 0.2, t), 2), "de_bearing_temp_c": round(61 + _wobble(8, 0.5, t), 1),
         "nde_bearing_temp_c": round(57 + _wobble(9, 0.5, t), 1)}
    if "motor_current_a" in a["limits"]:  # Cooler fan 3: damper hunting drives current (and a little vibration) up
        s = _surge(t)
        v["motor_current_a"] = round(505 + _wobble(11, 3, t) + 44 * s, 1)
        v["vibration_mm_s"] = round(v["vibration_mm_s"] + 1.1 * s, 2)
    return v


def alarm_of(asset_id: str, tag: str, v: float):
    lim = _ASSETS[asset_id]["limits"].get(tag)
    if not lim:
        return None
    if "trip" in lim and v >= lim["trip"]:
        return {"tag": tag, "level": "TRIP", "value": v, "limit": lim["trip"]}
    if "alarm" in lim and v >= lim["alarm"]:
        return {"tag": tag, "level": "HIGH", "value": v, "limit": lim["alarm"]}
    if "trip_low" in lim and v <= lim["trip_low"]:
        return {"tag": tag, "level": "TRIP", "value": v, "limit": lim["trip_low"]}
    if "alarm_low" in lim and v <= lim["alarm_low"]:
        return {"tag": tag, "level": "LOW", "value": v, "limit": lim["alarm_low"]}
    return None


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
    t = time.time()
    values = values_at(asset_id, t)
    trend_6h = {}
    if asset_id == "KL2-IDF-01":
        trend_6h = {"vibration_mm_s": [3.9, 4.6, 5.3, 5.9, 6.4, values["vibration_mm_s"]],
                    "de_bearing_temp_c": [64, 67, 70, 73, 76, values["de_bearing_temp_c"]]}
    alarms = [al for k, v in values.items() if (al := alarm_of(asset_id, k, v))]
    return {"asset_id": asset_id, "name": a["name"], "area": a.get("area"), "values": values, "limits": a["limits"],
            "active_alarms": alarms, "trend_last_6h": trend_6h, "source": "plant historian (simulated)",
            "timestamp": int(t)}


def _alarm_limit(lim: dict):
    """The value a reading must not cross, and on which side: (limit, +1 high / -1 low) or (None, 0)."""
    if "alarm" in lim:
        return lim["alarm"], 1
    if "alarm_low" in lim:
        return lim["alarm_low"], -1
    return None, 0


def history(asset_id: str, minutes: float = 5) -> dict:
    """Every reading of a machine over the last `minutes` (1 to 60), with a summary per reading: range,
    change, trend, and how often and how long it was past its alarm limit.

    The summary is worked out on 1-second samples (2 s past 30 min), so a surge of a few seconds is not
    missed between samples. The series returned for drawing is thinned to about 300 points, keeping in
    each bucket the sample furthest from the reading's typical value, so the peaks survive."""
    a = _ASSETS.get(asset_id)
    if not a:
        return {"error": f"unknown asset {asset_id}"}
    minutes = max(1.0, min(60.0, float(minutes or 5)))
    span = minutes * 60
    step = 1 if span <= 1800 else 2
    now = time.time()
    ts = [now - span + i * step for i in range(int(span // step) + 1)]
    rows = [values_at(asset_id, t) for t in ts]
    tags = {}
    for tag in rows[0]:
        ys = [r[tag] for r in rows]
        limit, side = _alarm_limit(a["limits"].get(tag, {}))
        over = [(side > 0 and y >= limit) or (side < 0 and y <= limit) for y in ys] if limit is not None else [False] * len(ys)
        # Separate excursions past the alarm limit: when each started (seconds ago), how long, how far.
        events, i = [], 0
        while i < len(ys):
            if over[i]:
                j = i
                while j + 1 < len(ys) and over[j + 1]:
                    j += 1
                peak = max(ys[i:j + 1]) if side > 0 else min(ys[i:j + 1])
                events.append({"ago_s": round(now - ts[i]), "lasted_s": (j - i + 1) * step, "peak": peak})
                i = j + 1
            else:
                i += 1
        # Trend: compare the medians of the first and last third (short spikes do not move a median)
        # against the normal swing of the reading (10th to 90th percentile).
        n, my = len(ys), sum(ys) / len(ys)
        srt = sorted(ys)
        p10, p50, p90 = srt[n // 10], srt[n // 2], srt[(9 * n) // 10]
        third = max(1, n // 3)
        drift = _median(ys[-third:]) - _median(ys[:third])
        swing = p90 - p10
        peaky = (srt[-1] - p90 > max(1.5 * swing, 0.05 * abs(p50))) or (p10 - srt[0] > max(1.5 * swing, 0.05 * abs(p50)))
        moved = abs(drift) > max(0.01 * abs(my), 0.5 * swing)
        trend = ("spiking" if len(events) >= 2 or (events and not over[-1] and not over[0]) or (peaky and not moved) else
                 "rising" if moved and drift > 0 else "falling" if moved else "steady")
        tags[tag] = {"now": ys[-1], "first": ys[0], "min": min(ys), "max": max(ys), "mean": round(my, 2), "typical": p50,
                     "change": round(ys[-1] - ys[0], 2), "per_min": round(drift / max(1e-9, minutes * 2 / 3), 3),
                     "trend": trend, "alarm_limit": limit, "limit_side": "high" if side > 0 else "low" if side < 0 else None,
                     "time_past_alarm_s": sum(over) * step, "past_alarm_whole_time": all(over), "past_alarm_now": over[-1],
                     "excursion_count": len(events), "excursions": events[-6:]}
    k = max(1, math.ceil(len(ts) / 300))
    buckets = [range(max(0, len(ts) - 1 - (b + 1) * k + 1), len(ts) - b * k) for b in range(math.ceil(len(ts) / k))][::-1]
    series = {}
    for tag in rows[0]:
        typical = tags[tag]["typical"]
        series[tag] = [rows[max(bk, key=lambda i: abs(rows[i][tag] - typical))][tag] for bk in buckets]
    return {"asset_id": asset_id, "name": a["name"], "minutes": minutes, "step_s": step * k, "from": int(ts[0]), "to": int(now),
            "t": [round(ts[bk[-1]] - now) for bk in buckets], "series": series, "tags": tags,
            "summary": summarize(a, minutes, tags), "source": "plant historian (simulated)"}


def _median(xs: list) -> float:
    xs = sorted(xs)
    return xs[len(xs) // 2]


def summarize(a: dict, minutes: float, tags: dict) -> str:
    """One plain sentence per reading, for the agent and for the evidence on a work order."""
    out = []
    for tag, s in tags.items():
        line = f"{NAMES.get(tag, tag)} {s['first']} to {s['now']} ({s['trend']}, typically {s['typical']}, range {s['min']} to {s['max']})"
        if s["past_alarm_whole_time"]:
            line += f", past its alarm {s['alarm_limit']} the whole time"
        elif s["excursions"]:
            n = s["excursion_count"]
            last = s["excursions"][-1]
            line += (f", past its alarm {s['alarm_limit']} {n} time{'s' if n > 1 else ''} for {s['time_past_alarm_s']} s in total, "
                     f"peak {s['max'] if s['limit_side'] == 'high' else s['min']}, "
                     + ("still past it now" if s["past_alarm_now"] else f"last one {last['ago_s']} s ago"))
        out.append(line)
    return f"Last {minutes:g} min of {a['name']}: " + "; ".join(out) + "."
