"""Never infer a job's success from an unrelated live build."""
import json
from pathlib import Path
import sqlite3


def inspect_result(project: dict, job: dict, exit_code: int) -> dict:
    result = {"published": False, "exit_code": exit_code, "build_id": None}
    try:
        events = []
        with Path(job["events"]).open(encoding="utf-8") as source:
            for index, line in enumerate(source):
                if index >= 1000 or len(line) > 8192:
                    raise ValueError("oversized event log")
                events.append(json.loads(line))
        published = [e for e in events if e.get("schema_version") == 1 and e.get("job_id") == job["id"]
                     and e.get("phase") == "publish" and e.get("state") == "completed"]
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
