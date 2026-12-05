"""Publish the plant documents to Vertex AI Search (the same kind of data store Gemini Enterprise searches).

    PROJECT_ID=<project> python scripts/setup_search.py

Idempotent; run it again after editing data/corpus to re-index. It:
  1. enables the Discovery Engine API and creates gs://<project>-plant-docs,
  2. builds the PDFs / HTML pages (scripts/build_corpus.py) and uploads them,
  3. creates the data store with the layout parser and layout-based chunking (tables and headings kept;
     200-token chunks so a manual section is one passage; chunking cannot be changed after creation),
  4. imports the documents (FULL: documents removed from the corpus are removed from the index),
  5. creates the search app (engine) and lets the Cloud Run service account query it.
Then deploy with SEARCH_ENGINE_ID=yantramitra-search (scripts/deploy.sh passes it through).

Cost: Vertex AI Search queries are billed per 1,000 (a free monthly allowance covers a demo); index
storage for these ~20 files is a few MB, inside the free storage quota.
Uses the gcloud CLI's login; needs `markdown` (pip install markdown) and, for PDFs, Chrome.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

PROJECT = os.environ.get("PROJECT_ID") or sys.exit("set PROJECT_ID")
LOCATION = os.environ.get("SEARCH_LOCATION", "global")
BUCKET = os.environ.get("CORPUS_BUCKET", f"gs://{PROJECT}-plant-docs")
BUCKET_REGION = os.environ.get("REGION", "asia-south1")
DATA_STORE = os.environ.get("SEARCH_DATA_STORE", "yantramitra-docs")
ENGINE = os.environ.get("SEARCH_ENGINE_ID", "yantramitra-plant-search")
SA = f"yantramitra-run@{PROJECT}.iam.gserviceaccount.com"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "build", "corpus")
API = f"https://discoveryengine.googleapis.com/v1/projects/{PROJECT}/locations/{LOCATION}/collections/default_collection"


def sh(*cmd, check=True):
    print("$", " ".join(cmd))
    return subprocess.run(cmd, check=check, capture_output=True, text=True)


def call(method, url, body=None):
    token = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                          "X-Goog-User-Project": PROJECT})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def wait(op, what):
    name = op.get("name")
    while name and not op.get("done"):
        time.sleep(5)
        _, op = call("GET", f"https://discoveryengine.googleapis.com/v1/{name}")
    if op.get("error"):
        sys.exit(f"{what} failed: {op['error']}")
    print(f"{what}: done")
    return op


def main():
    sh("gcloud", "services", "enable", "discoveryengine.googleapis.com", "storage.googleapis.com", "--project", PROJECT)
    if sh("gcloud", "storage", "buckets", "describe", BUCKET, "--project", PROJECT, check=False).returncode != 0:
        sh("gcloud", "storage", "buckets", "create", BUCKET, "--project", PROJECT, "--location", BUCKET_REGION,
           "--uniform-bucket-level-access")
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "build_corpus.py"), "--bucket", BUCKET, "--out", OUT], check=True)
    sh("gcloud", "storage", "rsync", "-r", "--delete-unmatched-destination-objects", OUT, f"{BUCKET}/corpus")

    code, _ = call("GET", f"{API}/dataStores/{DATA_STORE}")
    if code == 404:
        code, op = call("POST", f"{API}/dataStores?dataStoreId={DATA_STORE}", {
            "displayName": "YantraMitra plant documents",
            "industryVertical": "GENERIC", "solutionTypes": ["SOLUTION_TYPE_SEARCH"], "contentConfig": "CONTENT_REQUIRED",
            "documentProcessingConfig": {
                "defaultParsingConfig": {"layoutParsingConfig": {}},
                "chunkingConfig": {"layoutBasedChunkingConfig": {"chunkSize": 200, "includeAncestorHeadings": True}}}})
        if code >= 400:
            sys.exit(f"create data store failed: {op}")
        wait(op, "create data store")
    else:
        print("data store exists")

    code, op = call("POST", f"{API}/dataStores/{DATA_STORE}/branches/default_branch/documents:import", {
        "gcsSource": {"inputUris": [f"{BUCKET}/corpus/metadata.jsonl"], "dataSchema": "document"},
        "reconciliationMode": "FULL"})
    if code >= 400:
        sys.exit(f"import failed: {op}")
    op = wait(op, "import documents")
    print("  ", {k: v for k, v in (op.get("metadata") or {}).items() if k.endswith("Count")})

    code, _ = call("GET", f"{API}/engines/{ENGINE}")
    if code == 404:
        code, op = call("POST", f"{API}/engines?engineId={ENGINE}", {
            "displayName": "YantraMitra plant search", "solutionType": "SOLUTION_TYPE_SEARCH", "industryVertical": "GENERIC",
            "dataStoreIds": [DATA_STORE], "searchEngineConfig": {"searchTier": "SEARCH_TIER_ENTERPRISE"}})
        if code >= 400:
            sys.exit(f"create search app failed: {op}")
        wait(op, "create search app")
    else:
        print("search app exists")

    sh("gcloud", "projects", "add-iam-policy-binding", PROJECT, "--member", f"serviceAccount:{SA}",
       "--role", "roles/discoveryengine.viewer", "--condition=None", check=False)
    print(f"\nReady. Deploy with SEARCH_ENGINE_ID={ENGINE} (scripts/deploy.sh passes it to Cloud Run).")
    print("A fresh index can take a few minutes before searches return results.")


if __name__ == "__main__":
    main()
