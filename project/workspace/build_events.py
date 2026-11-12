"""Optional local structured events; absent environment leaves CLI unchanged."""
import json
import os
from pathlib import Path
import sys

from datetime import datetime, timezone

PHASES = {"discover", "symbols", "aidl_binder", "inheritance", "vendor", "service", "permission", "native", "codeql", "validation", "publish"}


def emit_event(path: Path, job_id: str, phase: str, state: str, build_id: str | None = None) -> None:
    if phase not in PHASES or state not in {"started", "completed", "failed"} or not job_id:
        raise ValueError("invalid build event")
    event = {"schema_version": 1, "job_id": job_id, "build_id": build_id, "phase": phase,
             "state": state, "timestamp": datetime.now(timezone.utc).isoformat()}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as output:
        output.write(json.dumps(event) + "\n")


if __name__ == "__main__":
    path, job_id = os.environ.get("ADMIN_EVENT_FILE"), os.environ.get("ADMIN_JOB_ID")
    if path and job_id:
        emit_event(Path(path), job_id, sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
