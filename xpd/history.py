"""Job history in SQLite: the source and parameters of the last N jobs, so a reprint re-renders
from the source. (Reused from the companion ESC/POS project's history module.)"""
import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created REAL NOT NULL,
    type TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    params TEXT NOT NULL DEFAULT '{}',
    source TEXT,
    blob TEXT,
    state TEXT NOT NULL,
    error TEXT,
    bytes INTEGER,
    seconds REAL,
    finished REAL
);
"""
FIELDS = ("id", "created", "type", "title", "params", "source", "blob", "state", "error", "bytes", "seconds", "finished")


class History:
    def __init__(self, state_dir, keep=50):
        os.makedirs(os.path.join(state_dir, "blobs"), exist_ok=True)
        self.dir, self.keep = state_dir, keep
        self.db = sqlite3.connect(os.path.join(state_dir, "history.sqlite3"), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()
        with self.lock, self.db:  # jobs that were queued or printing when the service stopped
            self.db.execute("UPDATE jobs SET state='failed', error='interrupted by a restart' "
                            "WHERE state IN ('queued', 'waiting', 'printing')")

    def add(self, type_, title, params, source=None, blob=None, blob_ext="bin"):
        with self.lock, self.db:
            cur = self.db.execute("INSERT INTO jobs (created, type, title, params, source, state) VALUES (?,?,?,?,?,?)",
                                  (time.time(), type_, title, json.dumps(params), source, "queued"))
            jid = cur.lastrowid
            if blob is not None:
                path = os.path.join(self.dir, "blobs", f"{jid}.{blob_ext}")
                with open(path, "wb") as f:
                    f.write(blob)
                self.db.execute("UPDATE jobs SET blob=? WHERE id=?", (path, jid))
        self.prune()
        return jid

    def update(self, jid, **fields):
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.lock, self.db:
            self.db.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), jid))

    def get(self, jid):
        with self.lock:
            row = self.db.execute(f"SELECT {','.join(FIELDS)} FROM jobs WHERE id=?", (jid,)).fetchone()
        return self._dict(row) if row else None

    def list(self, limit=50):
        with self.lock:
            rows = self.db.execute(f"SELECT {','.join(FIELDS)} FROM jobs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [self._dict(r) for r in rows]

    def prune(self):
        with self.lock, self.db:
            old = self.db.execute("SELECT id, blob FROM jobs WHERE id <= (SELECT MAX(id) FROM jobs) - ?",
                                  (self.keep,)).fetchall()
            for jid, blob in old:
                if blob and os.path.exists(blob):
                    os.remove(blob)
                self.db.execute("DELETE FROM jobs WHERE id=?", (jid,))

    def delete(self, jid):
        with self.lock, self.db:
            row = self.db.execute("SELECT blob FROM jobs WHERE id=?", (jid,)).fetchone()
            if row is None:
                return False
            if row[0] and os.path.exists(row[0]):
                os.remove(row[0])
            self.db.execute("DELETE FROM jobs WHERE id=?", (jid,))
        return True

    def clear(self, keep=()):
        with self.lock:
            ids = [r[0] for r in self.db.execute("SELECT id FROM jobs").fetchall() if r[0] not in keep]
        for jid in ids:
            self.delete(jid)
        return len(ids)

    @staticmethod
    def _dict(row):
        d = dict(zip(FIELDS, row))
        d["params"] = json.loads(d["params"] or "{}")
        return d
