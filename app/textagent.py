"""Text agent for engineers: same knowledge and plant tools, answered by Gemini Flash.

This is the agent we expose to Gemini Enterprise (see docs/GEMINI_ENTERPRISE.md).
It is read-only on purpose; writes go through the voice agent's confirm gate.
"""
import asyncio

from google import genai
from google.genai import types

from . import config
from .hedge import hedged
from .tools import DECLARATIONS, ToolBox

READ_ONLY = {"get_asset_status", "get_reading_history", "search_knowledge", "get_work_order_history", "check_spare_stock"}
SYSTEM = ("You help maintenance engineers in a cement plant. Use the tools for every plant fact, cite source ids, "
          "answer in the user's language, be brief. You cannot create work orders here; point them to the voice agent or CMMS.")


_client = None


async def answer(message: str) -> dict:
    global _client
    if _client is None:  # one client for the process: no new connection and auth per question
        _client = genai.Client(vertexai=True, project=config.PROJECT, location=config.TEXT_LOCATION)
    client = _client
    decls = [types.FunctionDeclaration(name=d["name"], description=d["description"], parameters=d["parameters"])
             for d in DECLARATIONS if d["name"] in READ_ONLY]
    cfg = types.GenerateContentConfig(system_instruction=SYSTEM, tools=[types.Tool(function_declarations=decls)],
                                      automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                                      thinking_config=types.ThinkingConfig(thinking_level="LOW"))
    contents = [types.Content(role="user", parts=[types.Part(text=message)])]
    tb = ToolBox()
    for _ in range(5):
        resp = await hedged(lambda: client.aio.models.generate_content(model=config.TEXT_MODEL, contents=list(contents), config=cfg),
                            after=6.0)
        calls = resp.function_calls or []
        if not calls:
            return {"answer": resp.text, "tools": tb.log}
        contents.append(resp.candidates[0].content)
        # The model often asks for readings, history and documents at once: fetch them in parallel.
        results = await asyncio.gather(*(tb.run(fc.name, dict(fc.args or {})) for fc in calls))
        parts = [types.Part(function_response=types.FunctionResponse(name=fc.name, response=r)) for fc, r in zip(calls, results)]
        contents.append(types.Content(role="user", parts=parts))
    return {"answer": "I could not finish that. Please ask more specifically.", "tools": tb.log}
