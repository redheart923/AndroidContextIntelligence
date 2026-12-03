from pathlib import Path
import sqlite3
import pytest

from admin_console.graph_queries import search_symbols, subgraph


def test_graph_queries_pin_identity_limit_results_and_do_not_write(tmp_path):
    database = tmp_path / "graph.db"
    schema = Path(__file__).parents[2] / "storage/schema.sql"
    with sqlite3.connect(database) as db:
        db.executescript(schema.read_text())
        for identity, kind, name in (("build", "GRAPH_BUILD", "build-test"), ("a", "JAVA_CLASS", "demo.Alpha"), ("b", "JAVA_CLASS", "demo.Beta")):
            db.execute("INSERT INTO node(node_id,node_type,qualified_name,display_name,extractor,extractor_version,updated_at) VALUES(?,?,?,?,?,?,?)",
                       (identity, kind, name, name, "fixture", "1", "now"))
    db.close()
    before = database.read_bytes()
    result = search_symbols(database, "demo.", limit=1)
    assert result["build_id"] == "build-test"
    assert result["next_cursor"] == "a"
    assert search_symbols(database, "demo.", result["next_cursor"], 1)["items"][0]["node_id"] == "b"
    assert not search_symbols(database, "%")["items"]
    assert subgraph(database, "a", expected_build_id="build-test")["metadata"]["build_id"] == "build-test"
    with pytest.raises(ValueError, match="changed"):
        subgraph(database, "a", expected_build_id="old")
    assert database.read_bytes() == before


def test_publication_view_rejects_reports_before_database_commit(tmp_path):
    import json
    from admin_console.build_results import publication_view
    (tmp_path / "data/workspace").mkdir(parents=True)
    manifest = tmp_path / "data/workspace/build-manifest.json"
    manifest.write_text(json.dumps({"status": "verified", "build_id": "new"}))
    db = tmp_path / "data/android_context.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE node(node_type TEXT,qualified_name TEXT,status TEXT)")
        con.execute("INSERT INTO node VALUES('GRAPH_BUILD','old','active')")
    con.close()
    assert publication_view(tmp_path)["current"] is None
    with sqlite3.connect(db) as con:
        con.execute("UPDATE node SET qualified_name='new'")
    con.close()
    assert publication_view(tmp_path)["current"]["build_id"] == "new"
    (tmp_path / "data/.publish-journal.json").write_text("{}")
    assert publication_view(tmp_path)["current"] is None
