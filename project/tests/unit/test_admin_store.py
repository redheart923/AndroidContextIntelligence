import concurrent.futures
import json
import sqlite3

import pytest

from admin_console.store import AdminStore


def test_projects_deduplicate_real_install_root_and_freeze_jobs(tmp_path):
    install = tmp_path / "install"
    install.mkdir()
    store = AdminStore(tmp_path / "admin.sqlite")
    project = store.create_project("Demo", str(install), [])
    with pytest.raises(ValueError):
        store.create_project("Duplicate", str(install / "."), [])
    config = {"inputs": [{"kind": "source_root", "path": str(install)}]}
    job = store.enqueue(project["id"], config)
    config["inputs"].clear()
    reopened = AdminStore(tmp_path / "admin.sqlite")
    assert len(reopened.get_job(job["id"])["config"]["inputs"]) == 1
    assert reopened.list_jobs(limit=1)["items"][0]["status"] == "queued"
    with pytest.raises(ValueError):
        store.enqueue("missing", {})


def test_claim_is_transactional_single_running_and_fifo(tmp_path):
    install = tmp_path / "install"
    install.mkdir()
    path = tmp_path / "state.sqlite"
    store = AdminStore(path)
    project = store.create_project("Demo", str(install), [])
    first = store.enqueue(project["id"], {})
    second = store.enqueue(project["id"], {})
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        claims = list(pool.map(lambda _: AdminStore(path).claim_next(), range(2)))
    claimed = [job for job in claims if job is not None]
    assert [job["id"] for job in claimed] == [first["id"]]
    assert store.transition(first["id"], "preflight", "failed", {"reason": "missing tool"})
    assert store.claim_next()["id"] == second["id"]


def test_transitions_validate_and_cancel_is_persistent(tmp_path):
    store = AdminStore(tmp_path / "state.sqlite")
    project = store.create_project("Demo", str(tmp_path), [])
    job = store.enqueue(project["id"], {})
    with pytest.raises(ValueError):
        store.transition(job["id"], "queued", "succeeded", {})
    assert not store.transition(job["id"], "running", "failed", {})
    assert store.request_cancel(job["id"])["status"] == "cancelled"
    assert store.claim_next() is None
    job = store.enqueue(project["id"], {})
    store.claim_next()
    assert store.transition(job["id"], "preflight", "running", {})
    assert store.request_cancel(job["id"])["status"] == "cancelling"
    assert store.recover_interrupted() == 1
    assert store.get_job(job["id"])["status"] == "interrupted"
    with pytest.raises(ValueError):
        store.list_jobs(limit=101)
    with pytest.raises(ValueError):
        store.list_jobs(cursor=-1)


def test_pagination_has_no_duplicate_or_missing_jobs(tmp_path):
    store = AdminStore(tmp_path / "state.sqlite")
    project = store.create_project("Demo", str(tmp_path), [])
    jobs = [store.enqueue(project["id"], {}) for _ in range(3)]
    first = store.list_jobs(limit=2)
    second = store.list_jobs(limit=2, cursor=first["next_cursor"])
    assert [j["id"] for j in first["items"] + second["items"]] == [j["id"] for j in jobs]
    assert second["next_cursor"] is None


def test_project_jobs_are_newest_first_without_other_project_hiding_them(tmp_path):
    store = AdminStore(tmp_path / "state.sqlite")
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.mkdir()
    two.mkdir()
    a = store.create_project("A", str(one), [])
    b = store.create_project("B", str(two), [])
    for _ in range(101):
        store.enqueue(a["id"], {})
    older = store.enqueue(b["id"], {})
    newer = store.enqueue(b["id"], {})
    first = store.list_jobs(limit=1, project_id=b["id"], newest=True)
    assert first["items"][0]["id"] == newer["id"]
    second = store.list_jobs(limit=1, cursor=first["next_cursor"], project_id=b["id"], newest=True)
    assert second["items"][0]["id"] == older["id"]
