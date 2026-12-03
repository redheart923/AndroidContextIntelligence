import json
from pathlib import Path
import sqlite3
import sys
import threading
import time

from admin_console.build_results import inspect_result
from admin_console.job_logs import read_log
from admin_console.paths import PathPolicy
from admin_console.store import AdminStore
from admin_console.worker import Worker


def test_result_requires_own_publish_event_and_matching_identity(tmp_path):
    root = tmp_path / "install"
    (root / "data/workspace").mkdir(parents=True)
    db = root / "data/android_context.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE node(node_type TEXT,qualified_name TEXT,status TEXT)")
        con.execute("INSERT INTO node VALUES('GRAPH_BUILD','build-one','active')")
    (root / "data/workspace/build-manifest.json").write_text(json.dumps({"status": "verified", "build_id": "build-one"}))
    events = tmp_path / "events.jsonl"
    job = {"id": "job-one", "events": str(events)}
    project = {"install_root": str(root)}
    assert not inspect_result(project, job, 0)["published"]
    # Shell may be interrupted after commit but before publish/completed event.
    events.write_text(json.dumps({"job_id": "job-one", "build_id": "build-one", "phase": "discover", "state": "started", "schema_version": 1}) + "\n")
    assert inspect_result(project, job, 143)["published"]
    (root / "data/.publish-journal.json").write_text("{}")
    assert not inspect_result(project, job, 0)["published"]
    (root / "data/.publish-journal.json").unlink()
    events.write_text(json.dumps({"job_id": "someone-else", "build_id": "build-one", "phase": "publish", "state": "completed"}) + "\n")
    assert not inspect_result(project, job, 0)["published"]
    events.write_text(json.dumps({"job_id": "job-one", "build_id": "build-one", "phase": "publish", "state": "completed", "schema_version": 1}) + "\n")
    assert inspect_result(project, job, 0)["published"]
    assert inspect_result(project, job, 143)["published"]  # Publish/TERM race does not imply rollback.
    (root / "data/workspace/build-manifest.json").write_text(json.dumps({"status": "verified", "build_id": "old"}))
    assert not inspect_result(project, job, 0)["published"]


def test_worker_runs_real_subprocess_and_cancels_group(tmp_path, monkeypatch):
    import admin_console.worker as module
    root = tmp_path / "install"
    root.mkdir()
    store = AdminStore(tmp_path / "admin/admin.sqlite")
    project = store.create_project("Demo", str(root), [])
    job = store.enqueue(project["id"], project)
    monkeypatch.setattr(module, "preflight", lambda *args: {"blocking": False, "checks": []})

    def command(project, job_dir):
        job_dir.mkdir(parents=True)
        return [sys.executable, "-u", "-c", "import time; print('worker-ready',flush=True); time.sleep(30)"], {"PATH": "/usr/bin:/bin"}

    monkeypatch.setattr(module, "build_command", command)
    worker = Worker(store, PathPolicy((tmp_path,)))
    thread = threading.Thread(target=worker.run_once)
    thread.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if store.get_job(job["id"])["status"] == "running":
            log = worker.jobs_root / job["id"] / "stdout.log"
            if log.exists() and "worker-ready" in log.read_text():
                break
        time.sleep(.02)
    store.request_cancel(job["id"])
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert store.get_job(job["id"])["status"] == "cancelled"
    result = read_log(worker.jobs_root / job["id"] / "stdout.log", 0)
    assert "worker-ready" in result["text"]
    assert result["next_offset"] > 0


def test_log_reads_are_bounded_and_report_truncation(tmp_path):
    path = tmp_path / "stdout.log"
    path.write_bytes(b"x" * 70000)
    result = read_log(path, 0)
    assert len(result["text"]) == 65536
    assert result["has_more"]


def test_deleted_unrelated_install_does_not_kill_worker(tmp_path, monkeypatch):
    store = AdminStore(tmp_path / "state.sqlite")
    deleted = tmp_path / "deleted"
    deleted.mkdir()
    store.create_project("Gone", str(deleted), [])
    deleted.rmdir()
    worker = Worker(store, PathPolicy((tmp_path,)))
    assert worker.run_once() is False
