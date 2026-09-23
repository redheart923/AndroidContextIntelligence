from __future__ import annotations

import sqlite3
from pathlib import Path

from graph.writer import Edge, GraphWriter, Node, OriginContext
from workspace.incremental_validation import (
    OriginSelector,
    revoke_origins,
    validate_origin_coverage,
)
from workspace.fact_origin import FactOrigin, fact_uri, record_origin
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


def origin(path: str) -> OriginContext:
    return OriginContext(
        "symbols",
        "demo",
        path,
        "a" * 64,
        "java-symbols/v1",
        "source_declaration",
    )


def test_revoking_one_shared_origin_keeps_fact(tmp_path: Path) -> None:
    path = database(tmp_path)
    writer = GraphWriter(path)
    node = Node("JAVA_CLASS:demo.Shared", "JAVA_CLASS", "Shared")
    writer.upsert_node(node, origin=origin("A.java"))
    writer.upsert_node(node, origin=origin("B.java"))
    writer.close()

    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        report = revoke_origins(
            connection,
            [OriginSelector("symbols", "demo", "A.java")],
        )
        assert report.origins_removed == 1
        assert report.facts_removed == 0
        assert report.shared_facts_retained == 1
        assert connection.execute(
            "SELECT 1 FROM node WHERE node_id='JAVA_CLASS:demo.Shared'"
        ).fetchone() == (1,)


def test_revoking_last_origin_removes_edges_before_nodes(tmp_path: Path) -> None:
    path = database(tmp_path)
    writer = GraphWriter(path)
    only = origin("Only.java")
    writer.upsert_node(
        Node("JAVA_CLASS:demo.Parent", "JAVA_CLASS", "Parent"),
        origin=only,
    )
    writer.upsert_node(
        Node("JAVA_CLASS:demo.Child", "JAVA_CLASS", "Child"),
        origin=only,
    )
    writer.upsert_edge(
        Edge("EXTENDS", "JAVA_CLASS:demo.Child", "JAVA_CLASS:demo.Parent"),
        origin=only,
    )
    writer.close()

    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        report = revoke_origins(
            connection,
            [OriginSelector("symbols", "demo", "Only.java")],
        )
        assert report.facts_removed == 3
        assert connection.execute("SELECT COUNT(*) FROM node").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM edge").fetchone() == (0,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_origin_coverage_reports_unowned_capability_facts(
    tmp_path: Path,
) -> None:
    path = database(tmp_path)
    writer = GraphWriter(path)
    writer.upsert_node(
        Node(
            "JAVA_CLASS:demo.Owned",
            "JAVA_CLASS",
            "Owned",
            extractor="java_symbol_importer",
        ),
        origin=origin("Owned.java"),
    )
    writer.upsert_node(
        Node(
            "JAVA_CLASS:demo.Legacy",
            "JAVA_CLASS",
            "Legacy",
            extractor="java_symbol_importer",
        )
    )
    writer.close()

    report = validate_origin_coverage(path, ["symbols"])

    coverage = report.capabilities["symbols"]
    assert coverage.status == "incomplete"
    assert coverage.owned_fact_count == 1
    assert coverage.unowned_fact_count == 1


def test_revoking_typed_origin_removes_typed_row_before_node(
    tmp_path: Path,
) -> None:
    path = database(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "INSERT INTO extraction_run VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "run-1", "call_graph", "d" * 64, "s" * 64, "aosp",
                "userdebug", "[]", "2", "1", "l" * 64, 1, 1,
                "complete", "now", "now", "{}",
            ),
        )
        for node_id, node_type in (
            ("JAVA_METHOD:demo.A#m()", "JAVA_METHOD"),
            ("SEMANTIC_DEFINITION:def", "SEMANTIC_DEFINITION"),
        ):
            connection.execute(
                "INSERT INTO node VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    node_id, node_type, node_id, node_id, "{}", "demo/A.java",
                    1, 2, "rev", "fixture", "1", "a" * 64, "active", "now",
                ),
            )
        connection.execute(
            """
            INSERT INTO semantic_definition VALUES(
              'SEMANTIC_DEFINITION:def','run-1','JAVA_METHOD:demo.A#m()',
              'demo.A#m()','java','method','demo','demo/A.java',1,1,2,1,
              'unique',?,'{}'
            )
            """,
            ("b" * 64,),
        )
        record_origin(
            connection,
            FactOrigin(
                fact_uri("semantic_definition", "SEMANTIC_DEFINITION:def"),
                "semantic_definition", "codeql_call_dataflow", "demo",
                "A.java", "b" * 64, "codeql", "1", "profile/v1", "rev",
                "codeql_query", {},
            ),
        )

        report = revoke_origins(
            connection,
            [OriginSelector("codeql_call_dataflow", "demo", "A.java")],
        )

        assert report.facts_removed == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM semantic_definition"
        ).fetchone() == (0,)
        assert connection.execute(
            "SELECT COUNT(*) FROM node WHERE node_id='SEMANTIC_DEFINITION:def'"
        ).fetchone() == (1,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_revoking_definition_node_removes_typed_dependent_first(
    tmp_path: Path,
) -> None:
    path = database(tmp_path)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "INSERT INTO extraction_run VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "run-1", "call_graph", "d" * 64, "s" * 64, "aosp",
                "userdebug", "[]", "2", "1", "l" * 64, 1, 1,
                "complete", "now", "now", "{}",
            ),
        )
        for node_id, node_type in (
            ("JAVA_METHOD:demo.A#m()", "JAVA_METHOD"),
            ("SEMANTIC_DEFINITION:def", "SEMANTIC_DEFINITION"),
        ):
            connection.execute(
                "INSERT INTO node VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    node_id, node_type, node_id, node_id, "{}", "demo/A.java",
                    1, 2, "rev", "fixture", "1", "a" * 64, "active", "now",
                ),
            )
        connection.execute(
            """
            INSERT INTO semantic_definition VALUES(
              'SEMANTIC_DEFINITION:def','run-1','JAVA_METHOD:demo.A#m()',
              'demo.A#m()','java','method','demo','demo/A.java',1,1,2,1,
              'unique',?,'{}'
            )
            """,
            ("b" * 64,),
        )
        record_origin(
            connection,
            FactOrigin(
                fact_uri("node", "SEMANTIC_DEFINITION:def"),
                "node", "codeql_call_dataflow", "demo", "A.java",
                "b" * 64, "codeql", "1", "profile/v1", "rev",
                "codeql_query", {},
            ),
        )

        report = revoke_origins(
            connection,
            [OriginSelector("codeql_call_dataflow", "demo", "A.java")],
        )

        assert report.facts_removed == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM semantic_definition"
        ).fetchone() == (0,)
        assert connection.execute(
            "SELECT COUNT(*) FROM node WHERE node_id='SEMANTIC_DEFINITION:def'"
        ).fetchone() == (0,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
