from pathlib import Path
import sqlite3
import pytest
from workspace.export_graph import export_graph


@pytest.fixture
def graph_db(tmp_path: Path) -> Path:
    path = tmp_path / "graph.db"
    schema = Path(__file__).resolve().parents[2] / "storage/schema.sql"
    with sqlite3.connect(path) as connection:
        connection.executescript(schema.read_text(encoding="utf-8"))
        for node_id, qname, status in (("base", "api.Base", "active"), ("child", "impl.Child", "active"), ("hidden", "impl.Hidden", "retired")):
            connection.execute("INSERT INTO node(node_id,node_type,qualified_name,display_name,extractor,extractor_version,status,updated_at) VALUES(?,?,?,?,?,?,?,?)", (node_id,"JAVA_CLASS",qname,qname,"fixture","1",status,"fixture"))
        for edge_id, target in (("e1", "base"), ("e2", "hidden")):
            connection.execute("INSERT INTO edge(edge_id,edge_type,from_node_id,to_node_id,extractor,extractor_version,updated_at,source_path,line_start) VALUES(?,?,?,?,?,?,?,?,?)", (edge_id,"EXTENDS","child",target,"fixture","1","fixture","demo/Child.java",4))
    # sqlite3's context manager commits but does not close. An unreachable WAL
    # writer could otherwise checkpoint during the later byte comparison.
    connection.close()
    return path


def test_exports_real_fields_and_only_active_endpoints(graph_db):
    before = graph_db.read_bytes()
    result = export_graph(graph_db, "impl.Child")
    assert [n["node_id"] for n in result["nodes"]] == ["base", "child"]
    assert result["edges"][0]["source_path"] == "demo/Child.java"
    assert result["edges"][0]["line_start"] == 4
    assert result["metadata"]["snapshot_id"] is None
    assert result["metadata"]["full_source_files_included"] is False
    assert graph_db.read_bytes() == before


def test_export_limits_and_filters_are_explicit(graph_db):
    result = export_graph(graph_db, "child", max_nodes=1)
    assert len(result["nodes"]) == 1
    assert result["metadata"]["truncated"] is True
    assert result["edges"] == []
    assert export_graph(graph_db, "child", depth=0)["edges"] == []
    assert len(export_graph(graph_db, "child", edge_types=("HAS_METHOD",))["nodes"]) == 1


def test_qualified_root_does_not_confuse_definition_and_logical_symbol(graph_db):
    with sqlite3.connect(graph_db) as connection:
        connection.execute("INSERT INTO node(node_id,node_type,qualified_name,display_name,extractor,extractor_version,updated_at) VALUES(?,?,?,?,?,?,?)", ("definition", "SYMBOL_DEFINITION", "impl.Child", "Child", "fixture", "1", "fixture"))
    assert export_graph(graph_db, "impl.Child")["root_node_id"] == "child"
    assert export_graph(graph_db, "definition")["root_node_id"] == "definition"


def test_export_rejects_missing_root_and_unsafe_limits(graph_db, tmp_path):
    with pytest.raises(ValueError, match="ambiguous"):
        export_graph(graph_db, "missing")
    with pytest.raises(ValueError, match="max_nodes"):
        export_graph(graph_db, "child", max_nodes=1001)
    missing = tmp_path / "absent.db"
    with pytest.raises(ValueError, match="does not exist"):
        export_graph(missing, "child")
    assert not missing.exists()
