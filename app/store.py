"""Persistence for the maintenance system (work orders, spares, permits) and usage counters.

Firestore in Cloud Run (state survives restarts), SQLite locally and in tests.
Both backends expose the same small key/value-collection interface.
"""
import json
import os
import sqlite3
import threading
from typing import Any, Optional

from . import config


class SqliteStore:
    def __init__(self, path: str):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS docs (coll TEXT, id TEXT, body TEXT, PRIMARY KEY (coll, id))")
        self._db.commit()

    def get(self, coll: str, doc_id: str) -> Optional[dict]:
        with self._lock:
            row = self._db.execute("SELECT body FROM docs WHERE coll=? AND id=?", (coll, doc_id)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, coll: str, doc_id: str, body: dict) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO docs VALUES (?,?,?)", (coll, doc_id, json.dumps(body)))
            self._db.commit()

    def delete(self, coll: str, doc_id: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM docs WHERE coll=? AND id=?", (coll, doc_id))
            self._db.commit()

    def list(self, coll: str) -> list:
        with self._lock:
            rows = self._db.execute("SELECT body FROM docs WHERE coll=?", (coll,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def incr(self, coll: str, doc_id: str, field: str, amount: float) -> float:
        with self._lock:
            row = self._db.execute("SELECT body FROM docs WHERE coll=? AND id=?", (coll, doc_id)).fetchone()
            body = json.loads(row[0]) if row else {}
            body[field] = body.get(field, 0) + amount
            self._db.execute("INSERT OR REPLACE INTO docs VALUES (?,?,?)", (coll, doc_id, json.dumps(body)))
            self._db.commit()
            return body[field]


class FirestoreStore:
    def __init__(self):
        from google.cloud import firestore  # imported lazily so local runs don't need it
        self._fs = firestore
        self._db = firestore.Client(project=config.PROJECT or None)

    def get(self, coll, doc_id):
        snap = self._db.collection(coll).document(doc_id).get()
        return snap.to_dict() if snap.exists else None

    def put(self, coll, doc_id, body):
        self._db.collection(coll).document(doc_id).set(body)

    def delete(self, coll, doc_id):
        self._db.collection(coll).document(doc_id).delete()

    def list(self, coll):
        return [d.to_dict() for d in self._db.collection(coll).stream()]

    def incr(self, coll, doc_id, field, amount):
        ref = self._db.collection(coll).document(doc_id)
        ref.set({field: self._fs.Increment(amount)}, merge=True)
        return (ref.get().to_dict() or {}).get(field, 0)


_store: Any = None


def get_store():
    global _store
    if _store is None:
        if config.STORE == "firestore":
            _store = FirestoreStore()
        else:
            os.makedirs(os.path.dirname(config.SQLITE_PATH) or ".", exist_ok=True)
            _store = SqliteStore(config.SQLITE_PATH)
    return _store


def reset_store_for_tests(path: str):
    global _store
    _store = SqliteStore(path)
    return _store
