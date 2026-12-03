"""Never infer a job's success from an unrelated live build."""
import json
from pathlib import Path
import sqlite3
from datetime import datetime, timezone


def publication_view(install_root: Path) -> dict:
    data = install_root / "data"
    result = {"current": None, "availability": "unavailable", "bundle_status": "unavailable", "rollback_available": False}
    try:
        if (data / ".publish-journal.json").exists():
            return {**result, "availability": "publishing_or_recovery_required"}
        manifest = json.loads((data / "workspace/build-manifest.json").read_text(encoding="utf-8"))
        db = sqlite3.connect((data / "android_context.db").resolve().as_uri() + "?mode=ro", uri=True)
        try:
            rows = db.execute("SELECT qualified_name FROM node WHERE node_type='GRAPH_BUILD' AND status='active'").fetchall()
        finally:
            db.close()
        if manifest.get("status") != "verified" or rows != [(manifest.get("build_id"),)] or (data / ".publish-journal.json").exists():
            return {**result, "availability": "inconsistent"}
        return {**result, "current": manifest, "availability": "published"}
    except (OSError, ValueError, sqlite3.Error):
        return result


def job_view(job: dict, jobs_root: Path) -> dict:
    stage = None
    try:
        with (jobs_root / job["id"] / "events.jsonl").open(encoding="utf-8") as source:
            for index, line in enumerate(source):
                if index >= 1000 or len(line) > 8192:
                    break
                event = json.loads(line)
                if event.get("schema_version") == 1 and event.get("job_id") == job["id"]:
                    stage = {k: event.get(k) for k in ("phase", "state", "build_id", "timestamp")}
    except (OSError, ValueError, TypeError):
        pass
    start = job["details"].get("started_at", job["created_at"])
    end = datetime.now(timezone.utc) if job["status"] in {"queued", "preflight", "running", "cancelling"} else datetime.fromisoformat(job["updated_at"])
    elapsed = max(0, int((end - datetime.fromisoformat(start)).total_seconds()))
    return {**job, "stage": stage, "elapsed_seconds": elapsed}


def inspect_result(project: dict, job: dict, exit_code: int) -> dict:
    result = {"published": False, "exit_code": exit_code, "build_id": None}
    try:
        events = []
        with Path(job["events"]).open(encoding="utf-8") as source:
            for index, line in enumerate(source):
                if index >= 1000 or len(line) > 8192:
                    raise ValueError("oversized event log")
                events.append(json.loads(line))
        published = [e for e in events if e.get("schema_version") == 1 and e.get("job_id") == job["id"] and e.get("build_id")]
        identities = {e["build_id"] for e in published}
        if len(identities) != 1:
            return result
        build_id = identities.pop()
        root = Path(project["install_root"]) / "data"
        manifest = json.loads((root / "workspace/build-manifest.json").read_text(encoding="utf-8"))
        if manifest.get("status") != "verified" or manifest.get("build_id") != build_id or (root / ".publish-journal.json").exists():
            return result
        db = sqlite3.connect((root / "android_context.db").resolve().as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("PRAGMA query_only=ON")
            rows = db.execute("SELECT qualified_name FROM node WHERE node_type='GRAPH_BUILD' AND status='active'").fetchall()
            if rows != [(build_id,)]:
                return result
        finally:
            db.close()
        return {**result, "published": True, "build_id": build_id}
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return result
