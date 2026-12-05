"""Render the plant corpus (data/corpus, data/history.json) into files for Vertex AI Search.

Manuals and SOPs become PDFs (as a plant would have them; printed with headless Chrome if it is
installed, otherwise HTML), wiki pages, chats and tickets become HTML pages. metadata.jsonl lists
every document with its gs:// location and metadata (doc id, type, machines, language, date).

    python scripts/build_corpus.py --bucket gs://<bucket> [--out build/corpus]

Needs the `markdown` package (pip install markdown).
"""
import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("GOOGLE_CLOUD_PROJECT", "")
from app.knowledge import load_documents  # noqa: E402

CSS = """body{font:15px/1.5 Arial,Helvetica,sans-serif;margin:40px;color:#111}h1{font-size:22px;margin:0 0 4px}
.meta{color:#555;font-size:13px;margin-bottom:24px}h2{font-size:17px;margin-top:28px;border-bottom:1px solid #ccc}
table{border-collapse:collapse;margin:12px 0}td,th{border:1px solid #999;padding:4px 8px;text-align:left;font-size:14px}"""
PDF_TYPES = {"manual", "sop"}


def chrome() -> str:
    for c in ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium", "chromium-browser"]:
        if os.path.exists(c) or shutil.which(c):
            return c
    return ""


def page(doc: dict) -> str:
    import markdown
    if doc["type"] == "ticket":
        wo = doc["ticket"]
        rows = "".join(f"<tr><th>{html.escape(k.replace('_', ' ').title())}</th><td>{html.escape(str(v))}</td></tr>"
                       for k, v in wo.items())
        body = f"<h2>Ticket</h2><table>{rows}</table>"
    else:
        md = doc["intro"] + "\n\n" + "\n\n".join(f"## {h}\n\n{t}" for h, t in doc["sections"])
        body = markdown.markdown(md, extensions=["tables"])
    meta = f"{doc['id']} · {doc['type']} · {doc.get('date', '')} · machines: {', '.join(doc['asset_ids']) or 'all'}"
    return (f"<!DOCTYPE html><html lang=\"{doc.get('lang', 'en')}\"><head><meta charset=\"utf-8\">"
            f"<title>{html.escape(doc['title'])}</title><style>{CSS}</style></head><body>"
            f"<h1>{html.escape(doc['title'])}</h1><div class=\"meta\">{html.escape(meta)}</div>{body}</body></html>")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bucket", required=True, help="gs://bucket the files will be uploaded to")
    ap.add_argument("--out", default=os.path.join(ROOT, "build", "corpus"))
    args = ap.parse_args()
    bucket = args.bucket.rstrip("/")
    shutil.rmtree(args.out, ignore_errors=True)
    os.makedirs(args.out)
    browser = chrome()
    if not browser:
        print("Chrome not found: manuals and SOPs are published as HTML instead of PDF.")
    lines = []
    for doc in load_documents():
        folder = doc["type"] + "s"
        os.makedirs(os.path.join(args.out, folder), exist_ok=True)
        name = doc["id"]
        html_text = page(doc)
        if doc["type"] in PDF_TYPES and browser:
            rel, mime = f"{folder}/{name}.pdf", "application/pdf"
            with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
                f.write(html_text)
            subprocess.run([browser, "--headless", "--disable-gpu", "--no-pdf-header-footer",
                            f"--print-to-pdf={os.path.join(args.out, rel)}", "file://" + f.name],
                           check=True, capture_output=True, timeout=60)
            os.unlink(f.name)
        else:
            rel, mime = f"{folder}/{name}.html", "text/html"
            with open(os.path.join(args.out, rel), "w", encoding="utf-8") as f:
                f.write(html_text)
        lines.append({"id": re.sub(r"[^a-z0-9_-]", "-", name.lower()),
                      "structData": {"doc_id": doc["id"], "title": doc["title"], "source_type": doc["type"],
                                     "asset_ids": doc["asset_ids"], "lang": doc.get("lang", "en"), "date": doc.get("date", "")},
                      "content": {"mimeType": mime, "uri": f"{bucket}/corpus/{rel}"}})
    with open(os.path.join(args.out, "metadata.jsonl"), "w", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n")
    kinds = {}
    for x in lines:
        kinds[x["structData"]["source_type"]] = kinds.get(x["structData"]["source_type"], 0) + 1
    print(f"{len(lines)} documents in {args.out}: " + ", ".join(f"{v} {k}" for k, v in sorted(kinds.items())))


if __name__ == "__main__":
    main()
