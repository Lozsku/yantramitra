"""Hedged requests: if a model call is slow, send the same call again and take whichever answers first.

Gemini on the "global" endpoint usually answers in 2 to 3 s but sometimes takes 15 to 45 s for the
same request (measured on this project, December 2026). A second identical request almost always
comes back fast, so waiting a few seconds and then racing a duplicate cuts the long tail at the cost
of an occasional extra call.
"""
import asyncio


async def hedged(make_call, after: float):
    first = asyncio.ensure_future(make_call())
    done, _ = await asyncio.wait({first}, timeout=after)
    if done:
        return first.result()
    second = asyncio.ensure_future(make_call())
    pending = {first, second}
    error = None
    while pending:
        done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if t.exception() is None:
                for p in pending:
                    p.cancel()
                return t.result()
            error = t.exception()
    raise error
