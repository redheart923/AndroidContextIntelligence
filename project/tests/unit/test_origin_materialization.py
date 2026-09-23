from __future__ import annotations

import sqlite3
import hashlib
from pathlib import Path

from collectors.facts.materializer import materialize_typed_facts
from collectors.facts.model import Evidence, EvidenceKind, SourceRange, SymbolFact
from graph.writer import Edge, GraphWriter, Node, OriginContext
from workspace.schema_migrations import apply_migrations


ROOT = Path(__file__).resolve().parents[2]


def database(tmp_path: Path) -> Path:
    path = tmp_path / "graph.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            (ROOT / "storage/schema.sql").read_text(encoding="utf-8")
        )
    apply_migrations(path, ROOT / "storage/migrations")
    return path


def test_writer_records_node_and_edge_origins(tmp_path: Path) -> None:
    path = database(tmp_path)
    writer = GraphWriter(path)
    origin = OriginContext(
        "native_symbols",
        "frameworks/base",
        "core/A.cpp",
        "a" * 64,
        "native-symbols/v1",
        "source_declaration",
    )

    writer.upsert_node(
        Node("N:a", "CPP_FUNCTION", "a", extractor="fixture"),
        origin=origin,
    )
    writer.upsert_node(
        Node("N:b", "CPP_FUNCTION", "b", extractor="fixture"),
        origin=origin,
    )
    writer.upsert_edge(
        Edge("CALLS", "N:a", "N:b", extractor="fixture"),
        origin=origin,
    )
    writer.close()

    with sqlite3.connect(path) as connection:
        counts = dict(
            connection.execute(
                "SELECT fact_kind, COUNT(*) FROM fact_origin "
                "GROUP BY fact_kind"
            )
        )
    assert counts == {"edge": 1, "node": 2}


def test_writer_origin_is_committed_with_its_fact(tmp_path: Path) -> None:
    path = database(tmp_path)
    writer = GraphWriter(path)
    origin = OriginContext(
        "symbols",
        "demo",
        "A.java",
        "b" * 64,
        "java-symbols/v1",
        "source_declaration",
    )
    writer.upsert_node(
        Node("JAVA_CLASS:demo.A", "JAVA_CLASS", "A"),
        origin=origin,
    )
    writer.close()

    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM node").fetchone() == (1,)
        assert connection.execute(
            "SELECT COUNT(*) FROM fact_origin"
        ).fetchone() == (1,)


def test_typed_materializer_derives_origin_from_evidence(tmp_path: Path) -> None:
    path = database(tmp_path)
    fact = SymbolFact(
        language="cpp",
        fact_kind="NATIVE_FUNCTION",
        logical_identity="CPP_FUNCTION:demo",
        source_range=SourceRange("frameworks/native/demo.cpp", 2, 3),
        evidence=Evidence(
            repository="frameworks/native",
            extractor="native-fixture",
            extractor_version="1",
            evidence_kind=EvidenceKind.SOURCE_DECLARATION,
            source_revision="c" * 40,
            content_fingerprint=hashlib.sha256(b"demo").hexdigest(),
            platform_identity="android-current",
            semantic_profile_version="native/v1",
        ),
        properties={},
    )

    materialize_typed_facts(path, (fact,), domain="native")

    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT capability,repository,relative_path,input_hash "
            "FROM fact_origin"
        ).fetchone() == (
            "native_symbols",
            "frameworks/native",
            "demo.cpp",
            fact.evidence.content_fingerprint,
        )
