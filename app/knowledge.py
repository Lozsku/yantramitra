"""Knowledge retrieval over manuals, SOPs, shift logs and past work orders.

Hybrid search: keyword scoring always works; Gemini embeddings (multilingual) are added
when Vertex AI is reachable, so a Telugu or Hindi query can still land on an English page.
In production the same tool is backed by Gemini Enterprise data stores (see docs/GEMINI_ENTERPRISE.md).
"""
import json
import logging
import math
import os
import re

from . import config

log = logging.getLogger("knowledge")

with open(os.path.join(config.DATA_DIR, "knowledge.json")) as f:
    DOCS = json.load(f)["documents"]
with open(os.path.join(config.DATA_DIR, "history.json")) as f:
    HISTORY = json.load(f)["work_orders"]

for wo in HISTORY:
    DOCS.append({"id": wo["id"], "title": f"Past work order {wo['id']} ({wo['date']})", "asset_id": wo["asset_id"], "lang": "en",
                 "text": f"{wo['date']}: {wo['problem']}. Cause: {wo['cause']}. Action: {wo['action']}. Downtime {wo['downtime_h']} h."})

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = set("the a an of to and or in on for is are with at by from this that it be as was were".split())
_SYN = {"vibration": ["vibration", "vib", "kampan", "kampana"], "bearing": ["bearing", "bearings"],
        "temperature": ["temperature", "temp", "heat"], "impeller": ["impeller", "blade", "buildup", "build"],
        "greasing": ["grease", "greasing", "lubrication"], "permit": ["permit", "loto", "lockout", "isolation"]}


def _tokens(text: str):
    toks = [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]
    out = []
    for t in toks:
        out.append(t)
        for k, vs in _SYN.items():
            if t in vs:
                out.append(k)
    return out


_DF = {}
for d in DOCS:
    for t in set(_tokens(d["title"] + " " + d["text"])):
        _DF[t] = _DF.get(t, 0) + 1

_emb_cache = None


def _embed(texts):
    from google import genai
    client = genai.Client(vertexai=True, project=config.PROJECT, location=config.TEXT_LOCATION)
    res = client.models.embed_content(model=config.EMBED_MODEL, contents=texts)
    return [e.values for e in res.embeddings]


def _cos(a, b):
    num = sum(x * y for x, y in zip(a, b))
    den = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return num / den if den else 0.0


def _doc_embeddings():
    global _emb_cache
    if _emb_cache is None:
        try:
            _emb_cache = _embed([d["title"] + ". " + d["text"] for d in DOCS])
        except Exception as e:  # no credentials / offline: keyword search only
            log.warning("embeddings unavailable, keyword search only: %s", e)
            _emb_cache = []
    return _emb_cache


def search(query: str, asset_id: str = "", k: int = 3, use_embeddings: bool = True) -> list:
    q = _tokens(query)
    n = len(DOCS)
    scores = []
    for d in DOCS:
        dt = _tokens(d["title"] + " " + d["text"])
        s = sum(math.log(1 + n / _DF.get(t, 1)) for t in q if t in dt)
        if asset_id and d.get("asset_id") == asset_id:
            s += 2.0
        scores.append(s)
    embs = _doc_embeddings() if use_embeddings and config.PROJECT else []
    if embs:
        try:
            qe = _embed([query])[0]
            top = max(scores) or 1.0
            scores = [s / top + 2.0 * _cos(qe, e) for s, e in zip(scores, embs)]
        except Exception as e:
            log.warning("query embedding failed: %s", e)
    ranked = sorted(zip(scores, DOCS), key=lambda x: -x[0])[:k]
    return [{"source": d["id"], "title": d["title"], "text": d["text"]} for s, d in ranked if s > 0]


def history(asset_id: str) -> list:
    return [wo for wo in HISTORY if wo["asset_id"] == asset_id]
