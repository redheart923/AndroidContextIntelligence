import json
import pytest

from workspace.build_events import emit_event


def test_events_bind_job_build_phase_and_append_in_order(tmp_path):
    path = tmp_path / "events.jsonl"
    emit_event(path, "job-1", "discover", "started", "build-1")
    emit_event(path, "job-1", "discover", "completed", "build-1")
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert [e["state"] for e in events] == ["started", "completed"]
    assert all(e["job_id"] == "job-1" and e["build_id"] == "build-1" for e in events)
    with pytest.raises(ValueError):
        emit_event(path, "job-1", "execute_shell", "completed", "build-1")
