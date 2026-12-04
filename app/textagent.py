"""Text agent for engineers: same knowledge and plant tools, answered by Gemini Flash.

This is the agent we expose to Gemini Enterprise (see docs/GEMINI_ENTERPRISE.md).
It is read-only on purpose; writes go through the voice agent's confirm gate.
"""
from google import genai
from google.genai import types

from . import config
from .tools import DECLARATIONS, ToolBox

READ_ONLY = {"get_asset_status", "search_knowledge", "get_work_order_history", "check_spare_stock"}
SYSTEM = ("You help maintenance engineers in a cement plant. Use the tools for every plant fact, cite source ids, "
          "answer in the user's language, be brief. You cannot create work orders here; point them to the voice agent or CMMS.")


async def answer(message: str) -> dict:
    client = genai.Client(vertexai=True, project=config.PROJECT, location=config.TEXT_LOCATION)
    decls = [types.FunctionDeclaration(name=d["name"], description=d["description"], parameters=d["parameters"])
             for d in DECLARATIONS if d["name"] in READ_ONLY]
    cfg = types.GenerateContentConfig(system_instruction=SYSTEM, tools=[types.Tool(function_declarations=decls)],
                                      automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
    contents = [types.Content(role="user", parts=[types.Part(text=message)])]
    tb = ToolBox()
    for _ in range(5):
        resp = await client.aio.models.generate_content(model=config.TEXT_MODEL, contents=contents, config=cfg)
        calls = resp.function_calls or []
        if not calls:
            return {"answer": resp.text, "tools": tb.log}
        contents.append(resp.candidates[0].content)
        parts = []
        for fc in calls:
            result = await tb.run(fc.name, dict(fc.args or {}))
            parts.append(types.Part(function_response=types.FunctionResponse(name=fc.name, response=result)))
        contents.append(types.Content(role="user", parts=parts))
    return {"answer": "I could not finish that. Please ask more specifically.", "tools": tb.log}
