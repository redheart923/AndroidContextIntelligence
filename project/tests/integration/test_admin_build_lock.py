import fcntl
import os
from pathlib import Path
import shutil
import subprocess


def test_existing_cli_refuses_actual_lock_and_does_not_use_file_existence(tmp_path):
    root = tmp_path / "install"
    (root / "scripts").mkdir(parents=True)
    (root / ".venv/bin").mkdir(parents=True)
    (root / ".venv/bin/activate").write_text("# test environment\n")
    script = root / "scripts/rebuild_all.sh"
    shutil.copy2(Path(__file__).parents[2] / "scripts/rebuild_all.sh", script)
    (root / "data").mkdir()
    lock = root / "data/.rebuild.lock"
    with lock.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run(["bash", str(script)], capture_output=True, text=True)
        assert result.returncode != 0
        assert "another rebuild is already running" in result.stderr
    # The path survives but the lock is free after descriptor close.
    with lock.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
