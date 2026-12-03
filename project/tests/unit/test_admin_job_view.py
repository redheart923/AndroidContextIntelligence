from datetime import datetime, timezone, timedelta
import json

from admin_console.build_results import job_view


def test_live_job_view_exposes_only_own_stage_and_actual_elapsed(tmp_path):
    root = tmp_path / "job-one"
    root.mkdir()
    event = {"schema_version": 1, "job_id": "job-one", "build_id": "build-one", "phase": "symbols", "state": "started", "timestamp": "2026-11-12T00:00:00+00:00"}
    (root / "events.jsonl").write_text(json.dumps(event) + "\n" + json.dumps({**event, "job_id": "other", "phase": "publish"}) + "\n")
    timestamp = (datetime.now(timezone.utc) - timedelta(seconds=3)).isoformat()
    result = job_view({"id": "job-one", "status": "running", "details": {"started_at": timestamp}, "created_at": timestamp, "updated_at": timestamp}, tmp_path)
    assert result["stage"]["phase"] == "symbols"
    assert 3 <= result["elapsed_seconds"] < 6
