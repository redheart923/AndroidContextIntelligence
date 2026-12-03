"""Durable local queue, kept separate from graph facts."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from .models import TRANSITIONS, now


class AdminStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS project (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL,
                    install_root TEXT NOT NULL UNIQUE, inputs TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS job (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
                    project_id TEXT NOT NULL REFERENCES project(id), config TEXT NOT NULL,
                    status TEXT NOT NULL, details TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT,
                    action TEXT NOT NULL, details TEXT NOT NULL, timestamp TEXT NOT NULL);
            """)
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _decode(row):
        if row is None:
            raise ValueError("record not found")
        result = dict(row)
        for field in ("inputs", "config", "details"):
            if field in result:
                result[field] = json.loads(result[field])
        return result

    def create_project(self, name, install_root, inputs):
        if not isinstance(name, str) or not name.strip() or len(name) > 120:
            raise ValueError("project name must be 1..120 characters")
        root = Path(install_root).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("installation must be a directory")
        identity = str(uuid4())
        try:
            with self.connect() as db:
                db.execute("INSERT INTO project VALUES (?,?,?,?,?)", (identity, name.strip(), str(root), json.dumps(inputs), now()))
        except sqlite3.IntegrityError as exc:
            raise ValueError("installation is already registered") from exc
        return self.get_project(identity)

    def get_project(self, identity):
        with self.connect() as db:
            return self._decode(db.execute("SELECT * FROM project WHERE id=?", (identity,)).fetchone())

    def list_projects(self):
        with self.connect() as db:
            return [self._decode(row) for row in db.execute("SELECT * FROM project ORDER BY created_at,id")]

    def enqueue(self, project_id, frozen_config):
        identity, timestamp = str(uuid4()), now()
        self.get_project(project_id)
        with self.connect() as db:
            db.execute("INSERT INTO job (id,project_id,config,status,created_at,updated_at) VALUES (?,?,?,'queued',?,?)",
                       (identity, project_id, json.dumps(frozen_config), timestamp, timestamp))
            db.execute("INSERT INTO audit(job_id,action,details,timestamp) VALUES (?,'queued','{}',?)", (identity, timestamp))
        return self.get_job(identity)

    def get_job(self, identity):
        with self.connect() as db:
            return self._decode(db.execute("SELECT * FROM job WHERE id=?", (identity,)).fetchone())

    def list_jobs(self, limit=100, cursor=0, *, project_id=None, newest=False):
        if type(limit) is not int or not 1 <= limit <= 100 or type(cursor) is not int or cursor < 0:
            raise ValueError("invalid pagination")
        with self.connect() as db:
            comparison = "(?=0 OR sequence<?)" if newest else "sequence>?"
            params = [cursor, cursor] if newest else [cursor]
            clause = ""
            if project_id is not None:
                clause = " AND project_id=?"
                params.append(project_id)
            order = "DESC" if newest else "ASC"
            rows = db.execute(f"SELECT * FROM job WHERE {comparison}{clause} ORDER BY sequence {order} LIMIT ?", (*params, limit + 1)).fetchall()
        items = [self._decode(row) for row in rows[:limit]]
        return {"items": items, "next_cursor": items[-1]["sequence"] if len(rows) > limit else None}

    def claim_next(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM job WHERE status IN ('preflight','running','cancelling') LIMIT 1").fetchone():
                return None
            row = db.execute("SELECT * FROM job WHERE status='queued' ORDER BY sequence LIMIT 1").fetchone()
            if row is None:
                return None
            db.execute("UPDATE job SET status='preflight',updated_at=? WHERE id=?", (now(), row["id"]))
            identity = row["id"]
        return self.get_job(identity)

    def transition(self, job_id, expected, target, details):
        if target not in TRANSITIONS.get(expected, set()):
            raise ValueError("invalid job transition")
        with self.connect() as db:
            result = db.execute("UPDATE job SET status=?,details=?,updated_at=? WHERE id=? AND status=?",
                                (target, json.dumps(details), now(), job_id, expected))
            if result.rowcount:
                db.execute("INSERT INTO audit(job_id,action,details,timestamp) VALUES (?,?,?,?)", (job_id, target, json.dumps(details), now()))
            return bool(result.rowcount)

    def request_cancel(self, job_id):
        job = self.get_job(job_id)
        target = {"queued": "cancelled", "preflight": "cancelled", "running": "cancelling"}.get(job["status"])
        if target:
            self.transition(job_id, job["status"], target, {"cancel_requested": True})
        return self.get_job(job_id)

    def recover_interrupted(self):
        with self.connect() as db:
            result = db.execute("UPDATE job SET status='interrupted',details=?,updated_at=? WHERE status IN ('preflight','running','cancelling')",
                                (json.dumps({"reason": "service restarted; inspect prior build before retry"}), now()))
            return result.rowcount
