"""Read-only availability checks; never installs dependencies."""
from pathlib import Path
import shutil
import hashlib
import json

from .commands import validate_inputs
from .paths import PathPolicy


def preflight(project: dict, policy: PathPolicy, *, tool_paths: dict | None = None) -> dict:
    checks = []

    def check(name, status, detail):
        checks.append({"name": name, "status": status, "detail": detail})

    validate_inputs(project["inputs"])
    try:
        root = policy.resolve(project["install_root"], kind="install_root")
        valid = (root / "scripts/rebuild_all.sh").is_file() and (root / ".venv/bin/python").is_file()
        check("installation", "ready" if valid else "missing", str(root))
        manifest_path = root / ".android-context-installation.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            expected = manifest["files"]["scripts/rebuild_all.sh"]
            actual = hashlib.sha256((root / "scripts/rebuild_all.sh").read_bytes()).hexdigest()
            check("managed_installation", "ready" if manifest.get("schema_version") == 1 and expected == actual else "missing", "managed rebuild script integrity")
        except (OSError, ValueError, KeyError, TypeError):
            check("managed_installation", "missing", "deploy with setup.sh before registering this installation")
    except ValueError as exc:
        check("installation", "missing", str(exc))
    for item in project["inputs"]:
        try:
            path = policy.resolve(item["path"], kind=item["kind"])
            policy.validate_tree(path)
            check(item["kind"], "ready", str(path))
        except ValueError as exc:
            check(item["kind"], "missing", str(exc))
    if not project["inputs"]:
        check("inputs", "missing", "register at least one source or vendor input")
    required = ["bash", "ctags", "sqlite3", "flock"]
    if any(item["kind"] == "vendor_artifacts" for item in project["inputs"]):
        required.append("jadx")
    if any(item["kind"] == "codeql_database" for item in project["inputs"]):
        required.append("codeql")
    for tool in required:
        path = tool_paths.get(tool) if tool_paths is not None else shutil.which(tool, path="/usr/local/bin:/usr/bin:/bin")
        check(tool, "ready" if path else "missing", path or "install manually in the terminal")
    if not any(item["kind"] == "codeql_database" for item in project["inputs"]):
        check("precise_call_dataflow", "degraded", "no verified CodeQL database registered")
    if any(item["kind"] == "decompiled_source" for item in project["inputs"]):
        check("decompiled_provenance", "unsupported", "unknown-artifact provenance binding requires an adapter; use APK/JAR import")
    return {"checks": checks, "blocking": any(c["status"] in {"missing", "unsupported"} for c in checks),
            "degraded": any(c["status"] == "degraded" for c in checks)}
