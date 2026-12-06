"""YantraMitra engineer agent (ADK): the typed door for maintenance engineers.

Answers from the same plant documents and live data as the voice agent:
  * documents: Vertex AI Search grounding on the YantraMitra search app (manuals, SOPs, wiki, shift chats,
    tickets), the same data store a Gemini Enterprise app can use;
  * live data: the YantraMitra API (readings and alarms, work order history, spare stock).
Read-only on purpose: work orders and permits are raised by voice, behind the spoken confirm gate.

Run locally:   adk web engineer_agent        (or adk run engineer_agent/yantramitra_engineer)
Deploy:        python engineer_agent/deploy.py   (Vertex AI Agent Engine; then register it in Gemini Enterprise)
"""
import os
from urllib.parse import quote

import httpx
from google.adk.agents import Agent
from google.adk.tools import VertexAiSearchTool

PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT", "yantramitra-516713")
ENGINE = os.environ.get("SEARCH_ENGINE_ID", "yantramitra-plant-search")
API = os.environ.get("YANTRAMITRA_URL", "https://yantramitra-8567287533.asia-south1.run.app").rstrip("/")
MODEL = os.environ.get("ENGINEER_MODEL", "gemini-3.5-flash")  # 3.8 Flash: same answers, about 4x slower here


def _get(path: str) -> dict:
    try:
        r = httpx.get(API + path, timeout=15)
    except httpx.HTTPError as e:
        return {"error": f"YantraMitra API unreachable: {e}"}
    if r.status_code >= 400:
        return {"error": f"{r.status_code}: {r.text[:200]}"}
    return r.json()


def get_asset_status(asset: str) -> dict:
    """Live readings, limits, active alarms and the 6-hour trend for one machine.

    Args:
        asset: machine id such as KL2-IDF-01, or its name such as "kiln 2 id fan".
    """
    return _get(f"/api/plant/{quote(asset)}")


def get_reading_history(asset: str, minutes: int = 5) -> dict:
    """How each reading of one machine behaved over the last few minutes: start and current value, range,
    trend (rising, falling, steady or spiking) and every time it went past its alarm limit.

    Args:
        asset: machine id such as CL2-CF-03, or its name such as "cooler fan 3".
        minutes: how far back to look, 1 to 60 (default 5).
    """
    h = _get(f"/api/plant/{quote(asset)}/history?minutes={int(minutes or 5)}")
    if not isinstance(h, dict) or "error" in h:
        return h
    return {k: h[k] for k in ("asset_id", "name", "minutes", "summary", "tags", "source")}


def get_work_order_history(asset: str) -> dict:
    """Past and open work orders for one machine, newest first, from the maintenance system.

    Args:
        asset: machine id such as KL2-IDF-01, or its name such as "raw mill bag house fan".
    """
    status = get_asset_status(asset)
    if "error" in status:
        return status
    wos = _get(f"/api/cmms/work-orders?asset_id={quote(status['asset_id'])}")
    return wos if isinstance(wos, dict) else {"asset_id": status["asset_id"], "work_orders": wos[:10]}


def check_spare_stock(part_no: str) -> dict:
    """Stock, reservations and store location of a spare part.

    Args:
        part_no: part number such as "22220 E" or "STR-40".
    """
    sp = _get(f"/api/cmms/spares/{quote(part_no.strip())}")
    return sp if "error" in sp else sp | {"free": sp["qty"] - sp["reserved"]}


plant_documents = VertexAiSearchTool(
    search_engine_id=f"projects/{PROJECT}/locations/global/collections/default_collection/engines/{ENGINE}",
    max_results=6, bypass_multi_tools_limit=True)

root_agent = Agent(
    name="yantramitra_engineer",
    model=MODEL,
    description="Maintenance knowledge agent for Line 2 of the demo cement plant: manuals, SOPs, reliability wiki, "
                "shift chats, work orders, live readings and spare stock.",
    instruction=(
        "You help maintenance engineers at a cement plant (Line 2). Machines: KL2-IDF-01 Kiln-2 ID fan, RM2-BHF-01 "
        "Raw mill bag house fan, CL2-CF-03 Cooler fan 3, CM2-PMP-02 Coal mill lube oil pump 2.\n"
        "- For live values and alarms use get_asset_status; for what was done before use get_work_order_history; "
        "for spares use check_spare_stock; for procedures, limits, lessons and what the shifts reported, search the "
        "plant documents. Shift chats may be in Telugu or Hindi: read them and report what they say in the user's language.\n"
        "- Never state a plant fact you did not get from a tool. Name your sources (manual section, SOP, wiki page, "
        "chat, work order number).\n"
        "- Reply in the user's language, briefly: the answer first, then the evidence.\n"
        "- You cannot create work orders or permits. Tell the user to raise them by voice in the YantraMitra app, "
        "where the technician confirms a spoken read-back, or in the CMMS."),
    tools=[get_asset_status, get_reading_history, get_work_order_history, check_spare_stock, plant_documents],
)
