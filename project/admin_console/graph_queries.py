"""Bounded read-only access to the current published generic graph."""
from contextlib import contextmanager
import sqlite3
import time

from workspace.export_graph import export_graph


@contextmanager
def open_graph(database):
    if not database.is_file():
        raise ValueError("no published graph; build a project first")
    connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    deadline = time.monotonic() + 3
    connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        yield connection
    finally:
        connection.close()


def graph_identity(connection):
    rows = connection.execute("SELECT qualified_name FROM node WHERE node_type='GRAPH_BUILD' AND status='active' LIMIT 2").fetchall()
    if len(rows) != 1:
        raise ValueError("published build identity missing or ambiguous")
    return rows[0][0]


def search_symbols(database, query, cursor="", limit=60):
    if not isinstance(query, str) or not 1 <= len(query) <= 200 or type(limit) is not int or not 1 <= limit <= 60:
        raise ValueError("query must be 1..200 characters; limit 1..60")
    if not isinstance(cursor, str) or len(cursor) > 2000:
        raise ValueError("invalid search cursor")
    prefix = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with open_graph(database) as connection:
        identity = graph_identity(connection)
        rows = connection.execute("SELECT node_id,node_type,qualified_name,display_name,source_path,line_start FROM node "
                                  "WHERE status='active' AND node_id>? AND (qualified_name LIKE ? ESCAPE '\\' OR display_name LIKE ? ESCAPE '\\') "
                                  "ORDER BY node_id LIMIT ?", (cursor, prefix, prefix, limit + 1)).fetchall()
        items = [dict(row) for row in rows[:limit]]
    return {"build_id": identity, "items": items, "next_cursor": items[-1]["node_id"] if len(rows) > limit else None}


def subgraph(database, root, depth=2, max_nodes=100, expected_build_id=None):
    with open_graph(database) as connection:
        before = graph_identity(connection)
    if expected_build_id and before != expected_build_id:
        raise ValueError("build changed; restart graph exploration")
    result = export_graph(database, root, depth=depth, max_nodes=max_nodes)
    with open_graph(database) as connection:
        if graph_identity(connection) != before:
            raise ValueError("build changed during query; retry")
    result["metadata"]["build_id"] = before
    return result
