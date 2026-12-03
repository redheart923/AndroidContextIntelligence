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


def test_binder_links_see_declarations_in_same_transaction(tmp_path: Path) -> None:
    from collectors.binder.aidl_binder_importer import (
        parse_aidl, build_simple_name_index, parse_java_binder_implementations,
        import_aidl_interfaces, import_binder_relations,
    )
    from graph.writer import GraphWriter, Node

    root = tmp_path / "aosp"
    root.mkdir()
    java = root / "A.java"
    java.write_text("package demo; class A extends IThing.Stub {}")
    aidl = root / "IThing.aidl"
    aidl.write_text("package demo; interface IThing { void run(); }")
    interface = parse_aidl(aidl)
    relations = parse_java_binder_implementations(java, build_simple_name_index([interface]))
    path = database(tmp_path)
    writer = GraphWriter(path)
    try:
        writer.upsert_node(Node(node_id="JAVA_CLASS:demo.A", node_type="JAVA_CLASS",
                                display_name="A", qualified_name="demo.A"))
        import_aidl_interfaces(writer, [interface], root)
        assert import_binder_relations(writer, path, relations, root) == (1, 0)
    finally:
        writer.close()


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


def test_aidl_adapter_tracks_cross_repository_link_inputs(tmp_path: Path) -> None:
    root = tmp_path / "aosp"
    java = root / "impl/A.java"
    aidl = root / "api/IThing.aidl"
    java.parent.mkdir(parents=True)
    aidl.parent.mkdir()
    java.write_text("package demo; class A extends IThing.Stub {}")
    aidl.write_text("package demo; interface IThing { void run(); }")
    files = tuple(FileState(repo, name, f"{repo}/{name}", language, source.stat().st_size,
                            hashlib.sha256(source.read_bytes()).hexdigest(), "rev")
                  for repo, name, language, source in (
                      ("impl", "A.java", "java", java), ("api", "IThing.aidl", "aidl", aidl)))
    plan = WorkspacePlan(str(root), tuple(RepositorySpec(repo, repo, True) for repo in ("impl", "api")),
                         (), ())
    snapshot = SourceSnapshot(1, "snapshot", "partial", False, "platform", (), files, ())
    path = database(tmp_path)
    context = CollectorExecutionContext(path, plan, snapshot, tmp_path / "raw", None)
    run_collector_request(CollectorRequest("java_symbols", "capability", (), ()), context)

    result = run_collector_request(CollectorRequest("aidl_binder", "file", ("api",), ("IThing.aidl",)), context)

    assert result.observed_paths == ("api/IThing.aidl", "impl/A.java")
    assert result.status == "complete"
    assert validate_origin_coverage(path, ["aidl_binder"]).capabilities["aidl_binder"].status == "complete"
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT from_node_id, to_node_id FROM edge WHERE edge_type='IMPLEMENTS_BINDER'").fetchall() == [
            ("JAVA_CLASS:demo.A", "AIDL_INTERFACE:demo.IThing")]
        from workspace.fact_origin import fact_uri
        edge_id = connection.execute("SELECT edge_id FROM edge WHERE edge_type='IMPLEMENTS_BINDER'").fetchone()[0]
        assert connection.execute(
            "SELECT DISTINCT repository, relative_path FROM fact_origin WHERE capability='aidl_binder' "
            "AND fact_uri=? ORDER BY repository", (fact_uri("edge", edge_id),)
        ).fetchall() == [("api", "IThing.aidl"), ("impl", "A.java")]

    # A global recompute removes the conjunction even though its Java input survives.
    aidl.unlink()
    remaining = SourceSnapshot(1, "snapshot2", "partial", False, "platform", (), (files[0],), ())
    run_collector_request(CollectorRequest("aidl_binder", "capability", (), ()),
                          CollectorExecutionContext(path, plan, remaining, tmp_path / "raw", None))
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM edge WHERE edge_type='IMPLEMENTS_BINDER'").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM node WHERE node_id='AIDL_INTERFACE:demo.IThing'").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM node WHERE node_id='JAVA_CLASS:demo.A'").fetchone() == (1,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_inheritance_adapter_uses_global_types_but_exact_source_scope(tmp_path: Path) -> None:
    root = tmp_path / "aosp"
    sources = (("base", "Base.java", "package api; public class Base {}"),
               ("child", "Child.java", "package impl; import api.Base; class Child extends Base {}"),
               ("other", "Other.java", "package extra; import api.Base; class Other extends Base {}"))
    files = []
    for repo, name, content in sources:
        source = root / repo / name
        source.parent.mkdir(parents=True)
        source.write_text(content)
        files.append(FileState(repo, name, f"{repo}/{name}", "java", source.stat().st_size,
                               hashlib.sha256(source.read_bytes()).hexdigest(), "rev"))
    plan = WorkspacePlan(str(root), tuple(RepositorySpec(repo, repo, True) for repo, _, _ in sources), (), ())
    snapshot = SourceSnapshot(1, "snapshot", "partial", False, "platform", (), tuple(files), ())
    path = database(tmp_path)
    context = CollectorExecutionContext(path, plan, snapshot, tmp_path / "raw", None)
    run_collector_request(CollectorRequest("java_symbols", "capability", (), ()), context)

    result = run_collector_request(CollectorRequest("java_inheritance", "file", ("child",), ("Child.java",)), context)

    assert result.observed_paths == ("child/Child.java",)
    assert result.status == "complete"
    assert validate_origin_coverage(path, ["java_inheritance"]).capabilities["java_inheritance"].status == "complete"
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT from_node_id, to_node_id FROM edge WHERE edge_type='EXTENDS'").fetchall() == [
            ("JAVA_CLASS:impl.Child", "JAVA_CLASS:api.Base")]
        assert connection.execute("SELECT DISTINCT relative_path FROM fact_origin WHERE capability='java_inheritance'").fetchall() == [("Child.java",)]
