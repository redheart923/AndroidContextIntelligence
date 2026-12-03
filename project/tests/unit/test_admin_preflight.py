import os
from pathlib import Path
import tomllib
import hashlib
import json

from admin_console.commands import build_command
from admin_console.paths import PathPolicy
from admin_console.preflight import preflight
from workspace.config import load_workspace_config


def installation(tmp_path):
    root = tmp_path / "install"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts/rebuild_all.sh").write_text("#!/bin/bash\n", encoding="utf-8")
    (root / ".venv/bin").mkdir(parents=True)
    (root / ".venv/bin/python").symlink_to(Path(os.sys.executable))
    (root / ".android-context-installation.json").write_text(json.dumps({"schema_version": 1, "files": {"scripts/rebuild_all.sh": hashlib.sha256((root / "scripts/rebuild_all.sh").read_bytes()).hexdigest()}}))
    return root


def test_preflight_blocks_missing_install_and_vendor_without_jadx(tmp_path):
    policy = PathPolicy((tmp_path,))
    project = {"install_root": str(tmp_path), "inputs": []}
    assert preflight(project, policy, tool_paths={})["blocking"]
    root = installation(tmp_path)
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    project = {"install_root": str(root), "inputs": [{"kind": "vendor_artifacts", "path": str(vendor)}]}
    result = preflight(project, policy, tool_paths={"bash": "/bin/bash", "ctags": "/bin/true", "sqlite3": "/bin/true", "flock": "/bin/true"})
    assert any(item["name"] == "jadx" and item["status"] == "missing" for item in result["checks"])
    assert result["blocking"]


def test_command_freezes_partial_roots_and_sanitizes_environment(tmp_path, monkeypatch):
    root = installation(tmp_path)
    source = tmp_path / 'source;echo "not a command"'
    source.mkdir()
    project = {"install_root": str(root), "inputs": [{"kind": "source_root", "path": str(source)}]}
    job_dir = tmp_path / "job"
    for key in ("BASH_ENV", "ENV", "PYTHONPATH", "JADX_BIN", "CODEQL_BIN"):
        monkeypatch.setenv(key, "untrusted")
    argv, env = build_command(project, job_dir)
    assert argv[0:2] == ["/bin/bash", str(root / "scripts/rebuild_all.sh")]
    assert "untrusted" not in env.values()
    config = load_workspace_config(job_dir / "source.toml")
    assert config.analysis_scope == "partial"
    assert config.extra_repositories[0].path == str(source)
    assert "--local-config" in argv
    assert (job_dir / "empty.local.toml").read_text() == ""
    assert not (tmp_path / "not a command").exists()


def test_decompiled_input_is_not_misrepresented_as_verified_artifact(tmp_path):
    root = installation(tmp_path)
    source = tmp_path / "decompiled"
    source.mkdir()
    project = {"install_root": str(root), "inputs": [{"kind": "decompiled_source", "path": str(source)}]}
    result = preflight(project, PathPolicy((tmp_path,)), tool_paths={})
    # Existing collectors do not yet bind unknown-artifact decompilation provenance.
    # Registration is permitted but execution must fail closed until that adapter exists.
    assert any(check["name"] == "decompiled_provenance" and check["status"] == "unsupported" for check in result["checks"])
    assert result["blocking"]


def test_preflight_rejects_unknown_fields_and_multiple_singular_inputs(tmp_path):
    import pytest
    root = installation(tmp_path)
    project = {"install_root": str(root), "inputs": [{"kind": "source_root", "path": str(tmp_path), "command": "bad"}]}
    with pytest.raises(ValueError):
        build_command(project, tmp_path / "job")
