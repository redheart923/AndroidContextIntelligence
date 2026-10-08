from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from collectors.source.ctags_importer import first_pass, second_pass
from workspace.schema_migrations import apply_migrations
from workspace.incremental_validation import validate_origin_coverage
from workspace.incremental_collectors import (
    CollectorExecutionContext, CollectorRequest, normalize_request,
    run_collector_request,
)
from workspace.models import WorkspacePlan, RepositorySpec, PlanTask
from workspace.snapshot import SourceSnapshot, FileState


ROOT = Path(__file__).resolve().parents[2]


def database(tmp_path: Path) -> Path:
    path = tmp_path / "graph.db"
    with sqlite3.connect(path) as connection:
        connection.executescript((ROOT / "storage/schema.sql").read_text())
    apply_migrations(path, ROOT / "storage/migrations")
    return path


def fixture(tmp_path: Path) -> tuple[Path, Path, dict]:
    root = tmp_path / "aosp"
    source = root / "demo/A.java"
    source.parent.mkdir(parents=True)
    source.write_text("package demo;\nclass A {\n void run() {}\n}\n")
    tags = tmp_path / "tags.jsonl"
    tags.write_text("\n".join(json.dumps(record) for record in (
        {"_type": "tag", "kind": "class", "name": "A", "path": str(source), "line": 2},
        {"_type": "tag", "kind": "method", "name": "run", "path": str(source), "line": 3,
         "scope": "A", "scopeKind": "class", "signature": "()"},
    )))
    inputs = {"schema_version": 1, "capability": "java_symbols", "files": {
        "demo/A.java": {"repository": "demo", "relative_path": "A.java",
                        "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
    }}
    return root, tags, inputs


def test_ctags_active_facts_have_origin_coverage(tmp_path: Path) -> None:
    root, tags, inputs = fixture(tmp_path)
    path = database(tmp_path)

    first_pass(tags, path, root, repository="demo", origin_input_map=inputs)
    second_pass(tags, path, root, origin_input_map=inputs)

    coverage = validate_origin_coverage(path, ["java_symbols"]).capabilities["java_symbols"]
    assert coverage.status == "complete"
    assert coverage.unowned_fact_count == 0
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM fact_origin").fetchone()[0] == (
            connection.execute("SELECT COUNT(*) FROM node").fetchone()[0]
            + connection.execute("SELECT COUNT(*) FROM edge").fetchone()[0]
        )
        assert connection.execute("SELECT DISTINCT input_hash FROM fact_origin").fetchall() == [
            (inputs["files"]["demo/A.java"]["sha256"],)
        ]


def test_ctags_missing_input_identity_does_not_commit_partial_facts(tmp_path: Path) -> None:
    root, tags, inputs = fixture(tmp_path)
    path = database(tmp_path)
    inputs["files"] = {}

    with pytest.raises(ValueError, match="missing origin input"):
        first_pass(tags, path, root, repository="demo", origin_input_map=inputs)

    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM node").fetchone() == (0,)


def test_aidl_request_is_promoted_to_capability_scope() -> None:
    value = normalize_request(CollectorRequest("aidl_binder", "file", ("demo",), ("IThing.aidl",)))
    assert value.scope_kind == "capability"
    assert value.repositories == ()
    assert value.paths == ()


def test_java_file_request_does_not_parse_unrelated_repository(tmp_path: Path) -> None:
    root, _, _ = fixture(tmp_path)
    other = root / "vendor/B.java"
    other.parent.mkdir()
    other.write_text("package vendor; class B {}")
    files = tuple(FileState(repo, name, f"{repo}/{name}", "java", source.stat().st_size,
                            hashlib.sha256(source.read_bytes()).hexdigest(), "rev")
                  for repo, name, source in (("demo", "A.java", root / "demo/A.java"),
                                             ("vendor", "B.java", other)))
    plan = WorkspacePlan(str(root),
        tuple(RepositorySpec(repo, repo, True) for repo in ("demo", "vendor")), (),
        tuple(PlanTask(repo, repo, "java", "symbols", "java_symbol_importer", "scheduled", 1)
              for repo in ("demo", "vendor")))
    snapshot = SourceSnapshot(1, "snapshot", "partial", False, "platform", (), files, ())
    path = database(tmp_path)
    context = CollectorExecutionContext(path, plan, snapshot, tmp_path / "raw", None)

    result = run_collector_request(CollectorRequest("java_symbols", "file", ("demo",), ("A.java",)), context)

    assert result.observed_paths == ("demo/A.java",)
    assert result.status == "complete"
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM node WHERE qualified_name='vendor.B'").fetchone() == (0,)
    assert validate_origin_coverage(path, ["java_symbols"]).capabilities["java_symbols"].status == "complete"


def test_collector_rejects_source_changed_since_snapshot(tmp_path: Path) -> None:
    root, _, _ = fixture(tmp_path)
    source = root / "demo/A.java"
    state = FileState("demo", "A.java", "demo/A.java", "java", source.stat().st_size,
                      hashlib.sha256(source.read_bytes()).hexdigest(), "rev")
    plan = WorkspacePlan(str(root), (RepositorySpec("demo", "demo", True),), (),
                         (PlanTask("demo", "demo", "java", "symbols", "java_symbol_importer", "scheduled", 1),))
    snapshot = SourceSnapshot(1, "snapshot", "partial", False, "platform", (), (state,), ())
    path = database(tmp_path)
    source.write_text("package demo; class Changed {}")

    with pytest.raises(ValueError, match="source changed since snapshot"):
        run_collector_request(CollectorRequest("java_symbols", "file", ("demo",), ("A.java",)),
                              CollectorExecutionContext(path, plan, snapshot, tmp_path / "raw", None))
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM node").fetchone() == (0,)
