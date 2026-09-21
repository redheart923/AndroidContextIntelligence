from __future__ import annotations

import sqlite3
from pathlib import Path

from workspace.fact_origin import (
    FactOrigin,
    fact_uri,
    parse_fact_uri,
    record_origin,
    write_snapshot_rows,
)
from workspace.models import RepositorySpec, WorkspacePlan
from workspace.schema_migrations import apply_migrations
from workspace.snapshot import collect_source_snapshot


PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = PROJECT_ROOT / "storage/migrations"


def migrated_connection(tmp_path: Path) -> sqlite3.Connection:
    database = tmp_path / "graph.db"
    with sqlite3.connect(database) as connection:
        connection.executescript(
            (PROJECT_ROOT / "storage/schema.sql").read_text(encoding="utf-8")
        )
    apply_migrations(database, MIGRATIONS)
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def sample_origin(relative_path: str = "src/A.java") -> FactOrigin:
    return FactOrigin(
        fact_uri=fact_uri("node", "JAVA_CLASS:pkg.A"),
        fact_kind="node",
        capability="symbols",
        repository="frameworks/base",
        relative_path=relative_path,
        input_hash="a" * 64,
        extractor="java_symbol_importer",
        extractor_version="1",
        semantic_profile_version="1",
        source_revision=None,
        evidence_kind="source",
        details={"line": 1},
    )


def snapshot_fixture(tmp_path: Path):
    aosp = tmp_path / "aosp"
    repository = aosp / "frameworks/base"
    repository.mkdir(parents=True)
    (repository / "A.java").write_text("class A {}\n", encoding="utf-8")
    config = tmp_path / "source.toml"
    config.write_text("[workspace]\n", encoding="utf-8")
    registry = tmp_path / "registry.toml"
    registry.write_text("[parsers]\n", encoding="utf-8")
    corrections = tmp_path / "corrections"
    corrections.mkdir()
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    plan = WorkspacePlan(
        aosp_root=str(aosp),
        repositories=(
            RepositorySpec(
                name="frameworks/base",
                path="frameworks/base",
                enabled=True,
                languages=("java",),
                revision_state="non_git",
            ),
        ),
        inventories=(),
        tasks=(),
        analysis_scope="partial",
    )
    return collect_source_snapshot(
        plan,
        source_config=config,
        local_config=None,
        parser_registry=registry,
        corrections_dir=corrections,
        migrations_dir=migrations,
        build_inputs=None,
    )


def test_fact_uri_round_trips_reserved_characters() -> None:
    identity = "JAVA_METHOD:pkg.权限#run(java.lang.String 100%)"

    uri = fact_uri("node", identity)

    assert parse_fact_uri(uri) == ("node", identity)
    assert " " not in uri
    assert "权限" not in uri


def test_record_origin_is_idempotent(tmp_path: Path) -> None:
    connection = migrated_connection(tmp_path)
    origin = sample_origin()

    record_origin(connection, origin)
    record_origin(connection, origin)

    assert connection.execute("SELECT count(*) FROM fact_origin").fetchone()[0] == 1
    assert connection.execute(
        "SELECT details_json FROM fact_origin"
    ).fetchone()[0] == '{"line":1}'
    connection.close()


def test_write_snapshot_rows_persists_repository_files_and_inputs(
    tmp_path: Path,
) -> None:
    connection = migrated_connection(tmp_path)
    snapshot = snapshot_fixture(tmp_path)

    write_snapshot_rows(
        connection,
        snapshot,
        build_id="build-1",
        parent_snapshot_id=None,
        semantic_fingerprint="b" * 64,
        status="verified",
    )

    assert connection.execute("SELECT count(*) FROM source_snapshot").fetchone()[0] == 1
    assert connection.execute("SELECT count(*) FROM source_file_state").fetchone()[0] == 1
    properties = connection.execute(
        "SELECT properties_json FROM source_snapshot"
    ).fetchone()[0]
    assert snapshot.input_identities[0].content_hash in properties
    connection.close()
