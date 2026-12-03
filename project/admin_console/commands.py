"""Freeze local inputs and create a fixed shell-free rebuild invocation."""
import json
import os
from pathlib import Path

from .paths import INPUT_KINDS


def validate_inputs(inputs):
    if not isinstance(inputs, list) or len(inputs) > 50:
        raise ValueError("inputs must be an array with at most 50 directories")
    singular = set()
    for item in inputs:
        if not isinstance(item, dict) or set(item) != {"kind", "path"} or item["kind"] not in INPUT_KINDS:
            raise ValueError("each input requires only kind and path")
        if not isinstance(item["path"], str):
            raise ValueError("input path must be a string")
        if item["kind"] in {"vendor_artifacts", "codeql_database"}:
            if item["kind"] in singular:
                raise ValueError("only one vendor directory and one CodeQL database are supported")
            singular.add(item["kind"])


def build_command(project: dict, job_dir: Path) -> tuple[list[str], dict[str, str]]:
    inputs = project["inputs"]
    validate_inputs(inputs)
    if any(item["kind"] == "decompiled_source" for item in inputs):
        raise ValueError("decompiled provenance adapter is not available")
    root = Path(project["install_root"])
    job_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    # JSON quoted strings are valid TOML basic strings for these filesystem paths.
    quoted = lambda value: json.dumps(str(value), ensure_ascii=False)
    sources = [item for item in inputs if item["kind"] == "source_root"]
    lines = ["[workspace]", f"aosp_root = {quoted(sources[0]['path'] if sources else root)}",
             'analysis_scope = "partial"', "auto_discover_manifest = false", "auto_enable_discovered = false",
             "[defaults]", 'exclude = [".git", ".repo", "out", "node_modules", "__pycache__"]']
    for index, source in enumerate(sources):
        lines += ["[[extra_repositories]]", f'name = "admin-source-{index}"', f"path = {quoted(source['path'])}", "enabled = true"]
    config = job_dir / "source.toml"
    config.write_text("\n".join(lines) + "\n", encoding="utf-8")
    local = job_dir / "empty.local.toml"
    local.write_text("", encoding="utf-8")
    build_inputs = job_dir / "build-inputs.toml"
    build_inputs.write_text("", encoding="utf-8")
    # Explicit empty build-inputs prevents implicit local configs from running tools.
    argv = ["/bin/bash", str(root / "scripts/rebuild_all.sh"), "--source-config", str(config),
            "--local-config", str(local), "--build-inputs", str(build_inputs), "--retain-history"]
    vendor = next((i["path"] for i in inputs if i["kind"] == "vendor_artifacts"), None)
    # Prevent an unregistered default vendor-input directory from being scanned.
    if vendor is None:
        # Vendor importer deliberately forbids inputs under data/. Keep this
        # generated empty input outside the graph data tree as well.
        empty_vendor = root / ".cache/admin-empty-vendor" / job_dir.name
        empty_vendor.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        empty_vendor.mkdir(mode=0o700)
        vendor = str(empty_vendor)
    argv += ["--vendor-input", vendor]
    for item in inputs:
        if item["kind"] == "codeql_database":
            argv += ["--codeql-db", item["path"]]
    env = {key: value for key, value in os.environ.items() if key in {"HOME", "USER", "LANG", "LC_ALL", "TMPDIR"}}
    env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
    env["PYTHONUNBUFFERED"] = "1"
    for path in (config, local, build_inputs):
        path.chmod(0o600)
    return argv, env
