"""Exercise the installed payload and real collectors on a tiny local source."""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from admin_console.paths import PathPolicy
from admin_console.preflight import preflight
from admin_console.store import AdminStore
from admin_console.worker import Worker


@pytest.mark.skipif(any(shutil.which(tool) is None for tool in ("ctags", "sqlite3", "flock")), reason="real collector tools are required")
def test_installed_console_builds_fixture_and_publishes_own_identity(tmp_path):
    repository = Path(__file__).parents[3]
    install = tmp_path / "install"
    result = subprocess.run([sys.executable, str(repository / "scripts/install_project.py"), "--fresh", "--source", str(repository / "project"), "--target", str(install), "--source-commit", "admin-e2e-fixture"], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    (install / ".venv").symlink_to(Path(sys.prefix), target_is_directory=True)
    source = tmp_path / "source"
    source.mkdir()
    (source / "Sample.java").write_text("package demo;\npublic class Sample { public void ping() {} }\n")
    policy = PathPolicy((tmp_path,))
    store = AdminStore(install / "data/admin/admin.sqlite")
    project = store.create_project("Fixture", str(install), [{"kind": "source_root", "path": str(source)}])
    assert not preflight(project, policy)["blocking"]
    job = store.enqueue(project["id"], project)
    worker = Worker(store, policy, trusted_install_roots=(install,))
    assert worker.run_once()
    completed = store.get_job(job["id"])
    log = (worker.jobs_root / job["id"] / "stdout.log").read_text()
    assert completed["status"] == "succeeded", log + repr(completed)
    assert completed["details"]["build_id"]
    verify = subprocess.run([sys.executable, str(repository / "scripts/install_project.py"), "--verify-only", "--target", str(install)], capture_output=True, text=True, timeout=60)
    assert verify.returncode == 0, verify.stdout + verify.stderr
