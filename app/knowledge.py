"""Knowledge retrieval over the plant's documents: manuals, SOPs, wiki pages, shift chats and tickets.

Two backends, same result shape ({source, title, text, type, lang, date}):

* Vertex AI Search (SEARCH_ENGINE_ID set): the corpus is published as PDFs and HTML pages to a
  Vertex AI Search data store (scripts/setup_search.sh), parsed by the layout parser and split into
  chunks. This is the same kind of data store a Gemini Enterprise app searches, so the voice agent
  and Gemini Enterprise answer from one index.
* Local hybrid search (offline, tests, or if Vertex AI Search fails): keyword scoring plus
  multilingual Gemini embeddings over the same source files, so a Telugu chat still answers an
  English question.

Both drop weak matches: when nothing in the documents is relevant the agent is told so, instead of
being handed three loosely related pages to sound confident about.
"""
import asyncio
import glob
import json
import logging
import math
import os
import re
import time

from . import config

log = logging.getLogger("knowledge")

CORPUS_DIR = os.path.join(config.DATA_DIR, "corpus")
TYPE_LABEL = {"manual": "manual", "sop": "SOP", "wiki": "reliability wiki", "chat": "shift chat", "ticket": "work order"}


# ---------- corpus ----------

def _front_matter(raw: str):
    meta, body = {}, raw
    if raw.startswith("---"):
        head, body = raw[3:].split("\n---", 1)
        for line in head.strip().splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
    meta["asset_ids"] = [a.strip() for a in meta.get("asset_ids", "").split(",") if a.strip() and a.strip() != "any"]
    return meta, body.strip()


def load_documents() -> list:
    """Every source document: {id, title, type, asset_ids, lang, date, intro, sections: [(heading, text)]}."""
    docs = []
    for path in sorted(glob.glob(os.path.join(CORPUS_DIR, "*", "*.md"))):
        with open(path, encoding="utf-8") as f:
            meta, body = _front_matter(f.read())
        parts = re.split(r"^## +(.+)$", body, flags=re.M)
        docs.append(meta | {"intro": parts[0].strip(), "path": path,
                            "sections": [(parts[i].strip(), parts[i + 1].strip()) for i in range(1, len(parts), 2)]})
    with open(os.path.join(config.DATA_DIR, "history.json"), encoding="utf-8") as f:
        for wo in json.load(f)["work_orders"]:
            text = (f"Work order {wo['id']} on {wo['asset_id']}, {wo['date']}. Problem: {wo['problem']}. Cause: {wo['cause']}. "
                    f"Action: {wo['action']}. Downtime {wo['downtime_h']} h. Status: {wo['status']}." +
                    (f" Notes: {wo['notes']}" if wo.get("notes") else ""))
            docs.append({"id": wo["id"], "title": f"Work order {wo['id']}: {wo['problem']}", "type": "ticket",
                         "asset_ids": [wo["asset_id"]], "lang": "en", "date": wo["date"], "intro": "",
                         "sections": [("", text)], "ticket": wo})
    return docs


def _cite(doc: dict, heading: str) -> str:
    m = re.match(r"(\d+(?:\.\d+)*)\s", heading + " ")
    if m:
        return f"{doc['id']} §{m.group(1)}"
    return f"{doc['id']} ({heading})" if heading and len(doc["sections"]) > 1 else doc["id"]


def chunks() -> list:
    """One searchable passage per section, cited like 'MAN-IDF-01 §6.3'."""
    out = []
    for d in load_documents():
        for heading, text in d["sections"] or [("", d["intro"])]:
            title = f"{d['title']}: {heading}" if heading else d["title"]
            out.append({"source": _cite(d, heading), "doc_id": d["id"], "title": title, "text": text, "type": d["type"],
                        "asset_ids": d["asset_ids"], "lang": d.get("lang", "en"), "date": d.get("date", "")})
    return out


CHUNKS = chunks()

# ---------- local hybrid search ----------

_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = set("the a an of to and or in on for is are with at by from this that it be as was were what how why when "
            "do does did there any i we you my our".split())
_SYN = {"vibration": ["vibration", "vib", "kampan", "kampana"], "bearing": ["bearing", "bearings"],
        "temperature": ["temperature", "temp", "heat", "hot"], "impeller": ["impeller", "blade", "buildup", "build"],
        "greasing": ["grease", "greasing", "greased", "lubrication", "nipple"],
        "permit": ["permit", "loto", "lockout", "isolation"], "stock": ["stock", "spare", "spares", "store"]}


def _tokens(text: str):
    out = []
    for t in _TOKEN.findall(text.lower()):
        if t in _STOP:
            continue
        out.append(t)
        out += [k for k, vs in _SYN.items() if t in vs and k != t]
    return out


_DOC_TOKENS = [set(_tokens(c["title"] + " " + c["text"])) for c in CHUNKS]
_DF = {}
for _ts in _DOC_TOKENS:
    for _t in _ts:
        _DF[_t] = _DF.get(_t, 0) + 1

_emb_cache, _emb_failed_at = None, 0.0
EMBED_MIN = 0.58      # cosine below this is "not about the question" (off-topic questions score about 0.5)
KEYWORD_MIN = 0.34    # share of the query's informative words a passage must contain, offline


_genai = None


def _client():
    # Keep one client: a client that is garbage collected closes its HTTP connection mid-request.
    global _genai
    if _genai is None:
        from google import genai
        _genai = genai.Client(vertexai=True, project=config.PROJECT, location=config.EMBED_LOCATION)
    return _genai


def _embed(texts):
    res = _client().models.embed_content(model=config.EMBED_MODEL, contents=texts)
    return [e.values for e in res.embeddings]


def _cos(a, b):
    num = sum(x * y for x, y in zip(a, b))
    den = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return num / den if den else 0.0


def _doc_embeddings():
    global _emb_cache, _emb_failed_at
    if _emb_cache is None and time.time() - _emb_failed_at > 300:  # retry a failed start after 5 minutes
        try:
            _emb_cache = _embed([c["title"] + ". " + c["text"] for c in CHUNKS])
        except Exception as e:  # no credentials / offline: keyword search only
            log.warning("embeddings unavailable, keyword search only: %s", e)
            _emb_failed_at = time.time()
    return _emb_cache or []


RECENT_BOOST = 0.08


def _recent(kind: str, date: str, days: int = None) -> bool:
    """Field reports (chats, tickets) from the last month: what happened this week matters more than last year."""
    days = config.RECENT_DAYS if days is None else days
    if kind not in ("chat", "ticket") or not date:
        return False
    try:
        return (time.time() - time.mktime(time.strptime(date, "%Y-%m-%d"))) < days * 86400
    except ValueError:
        return False


def local_search(query: str, asset_id: str = "", k: int = 4, use_embeddings: bool = True) -> list:
    q = set(_tokens(query))
    n = len(CHUNKS)
    idf = {t: math.log(1 + n / _DF.get(t, 0.5)) for t in q}
    total = sum(idf.values()) or 1.0
    cover = [sum(idf[t] for t in q if t in dt) / total for dt in _DOC_TOKENS]
    boost = [(0.15 if asset_id and asset_id in c["asset_ids"] else 0.0) + (RECENT_BOOST if _recent(c["type"], c["date"]) else 0.0)
             for c in CHUNKS]
    embs = _doc_embeddings() if use_embeddings and config.PROJECT else []
    sims = None
    if embs:
        try:
            qe = _embed([query])[0]
            sims = [_cos(qe, e) for e in embs]
        except Exception as e:
            log.warning("query embedding failed: %s", e)
    if sims:
        scored = [(s + 0.3 * c + b, s >= EMBED_MIN or c >= 0.6) for s, c, b in zip(sims, cover, boost)]
    else:
        scored = [(c + b, c >= KEYWORD_MIN) for c, b in zip(cover, boost)]
    items = [(s, ch["doc_id"], ch, _recent(ch["type"], ch["date"]) and asset_id in ch["asset_ids"])
             for (s, keep), ch in zip(scored, CHUNKS) if keep]
    return [_result(ch, round(s, 3)) for s, _, ch, _ in _diverse(items, k, keep_report=bool(asset_id))]


PER_DOC = 2


def _diverse(scored: list, k: int, keep_report: bool = False) -> list:
    """Best first, at most PER_DOC passages per document, so one long page cannot crowd out the other sources.

    Items are (score, doc_id, payload, is_recent_report_for_the_machine). With keep_report, the best recent field
    report about the machine (a chat or ticket from the last 30 days that passed the relevance threshold) keeps the
    last slot even if manual pages outscore it: what the last shifts saw is the context most often missing."""
    ranked = sorted(scored, key=lambda x: -x[0])
    out, count = [], {}
    for item in ranked:
        if count.get(item[1], 0) < PER_DOC:
            count[item[1]] = count.get(item[1], 0) + 1
            out.append(item)
        if len(out) == k:
            break
    if keep_report and out and not any(i[3] for i in out):
        report = next((i for i in ranked if i[3]), None)
        if report:
            out[-1] = report
    return out


def _result(ch: dict, score) -> dict:
    return {"source": ch["source"], "title": ch["title"], "text": ch["text"], "type": TYPE_LABEL.get(ch["type"], ch["type"]),
            "lang": ch["lang"], "date": ch["date"], "score": score}


# ---------- Vertex AI Search ----------

_creds = None


def _token() -> str:
    global _creds
    import google.auth
    import google.auth.transport.requests
    if _creds is None:
        _creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not _creds.valid:
        _creds.refresh(google.auth.transport.requests.Request())
    return _creds.token


async def vertex_search(query: str, asset_id: str = "", k: int = 4) -> list:
    import httpx
    from . import plant
    a = plant.assets().get(asset_id)
    q = f"{query} ({a['name']})" if a and a["name"].lower() not in query.lower() else query
    url = (f"https://discoveryengine.googleapis.com/v1/projects/{config.PROJECT}/locations/{config.SEARCH_LOCATION}"
           f"/collections/default_collection/engines/{config.SEARCH_ENGINE_ID}/servingConfigs/default_search:search")
    body = {"query": q, "pageSize": 20, "relevanceThreshold": "LOW",
            "contentSearchSpec": {"searchResultMode": "CHUNKS", "chunkSpec": {"numPreviousChunks": 0, "numNextChunks": 0}}}
    token = await asyncio.to_thread(_token)
    async with httpx.AsyncClient(timeout=8) as c:
        r = await c.post(url, json=body, headers={"Authorization": f"Bearer {token}", "X-Goog-User-Project": config.PROJECT})
    r.raise_for_status()
    scored = []
    for res in r.json().get("results", []):
        ch = res.get("chunk") or {}
        meta = ch.get("documentMetadata") or {}
        sd = meta.get("structData") or {}
        text = _clean(ch.get("content") or "")
        kind, date = sd.get("source_type", ""), sd.get("date", "")
        score = float(ch.get("relevanceScore", 0) or 0) + (RECENT_BOOST if _recent(kind, date) else 0.0)
        about = asset_id and asset_id in (sd.get("asset_ids") or [])
        scored.append((score, sd.get("doc_id") or meta.get("title", ""), {
            "source": _section_cite(sd.get("doc_id") or meta.get("title", ""), text),
            "title": meta.get("title") or sd.get("title", ""), "text": text[:1600],
            "type": TYPE_LABEL.get(kind, kind), "lang": sd.get("lang", ""), "date": date, "score": round(score, 3)},
            bool(about) and _recent(kind, date)))
    return [res for _, _, res, _ in _diverse(scored, k, keep_report=bool(asset_id))]


def _section_cite(doc_id: str, text: str) -> str:
    """The layout parser keeps section headings in each chunk: '## 6.3 High vibration...' -> 'MAN-IDF-01 §6.3'.
    A chunk can span short sections, so every section it covers is named."""
    nums = re.findall(r"^#+\s*(\d+(?:\.\d+)*)\s", text, flags=re.M)
    if nums and doc_id.startswith(("MAN-", "SOP-")):
        return f"{doc_id} " + ", ".join(f"§{n}" for n in dict.fromkeys(nums))
    heads = [h for h in re.findall(r"^##\s+(.+)$", text, flags=re.M) if h.strip() not in ("Chat export", "Shift log", "Ticket")]
    return f"{doc_id} ({heads[0].strip()})" if heads and doc_id.startswith("WIKI-") else doc_id


def _clean(text: str) -> str:
    """Drop the layout parser's table markers; the agent reads the markdown table itself."""
    text = re.sub(r"_START_OF_TABLE_\s*TABLE_IN_MARKDOWN:\s*|_END_OF_TABLE_", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


async def search(query: str, asset_id: str = "", k: int = 4) -> dict:
    """{results, backend, ms}. Vertex AI Search when configured, else (or on failure) the local index."""
    t0 = time.perf_counter()
    if config.SEARCH_ENGINE_ID and config.PROJECT:
        try:
            res = await vertex_search(query, asset_id, k)
            return {"results": res, "backend": "vertex-ai-search", "ms": round((time.perf_counter() - t0) * 1000)}
        except Exception as e:
            log.warning("Vertex AI Search failed, using the local index: %s", e)
    res = await asyncio.to_thread(local_search, query, asset_id, k)
    return {"results": res, "backend": "local", "ms": round((time.perf_counter() - t0) * 1000)}
