"""Export a bounded, read-only SQLite subgraph for the local browser explorer."""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_RELATIONS = (
    "EXTENDS", "IMPLEMENTS_JAVA_INTERFACE", "IMPLEMENTS_BINDER", "HAS_METHOD",
    "HAS_MEMBER", "REGISTERED_AS", "EXPOSED_AS_LOCAL_SERVICE", "AIDL_HAS_METHOD",
)


def _record(row: sqlite3.Row) -> dict:
    value = dict(row)
    value["properties"] = json.loads(value.pop("properties_json", "{}"))
    return value


def export_graph(database: Path, root: str, *, depth: int = 2,
                 max_nodes: int = 300, edge_types: tuple[str, ...] = DEFAULT_RELATIONS) -> dict:
    if not database.is_file():
        raise ValueError(f"database does not exist: {database}")
    if not 0 <= depth <= 4 or not 1 <= max_nodes <= 1000:
        raise ValueError("depth must be 0..4 and max_nodes must be 1..1000")
    if not edge_types or len(edge_types) > 30:
        raise ValueError("provide 1..30 relationship types")
    connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        matches = connection.execute("SELECT node_id FROM node WHERE status='active' AND node_id=?", (root,)).fetchall()
        if not matches:
            matches = connection.execute(
                "SELECT node_id FROM node WHERE status='active' AND qualified_name=? "
                "AND node_type!='SYMBOL_DEFINITION' ORDER BY node_id LIMIT 3", (root,),
            ).fetchall()
        if len(matches) != 1:
            raise ValueError("root not found or ambiguous; provide an exact node_id or qualified_name")
        root_id = matches[0][0]
        ids, frontier = {root_id}, {root_id}
        truncated = False
        type_slots = ",".join("?" for _ in edge_types)
        for _ in range(depth):
            if not frontier:
                break
            next_frontier = set()
            # Per-node LIMIT bounds work even for a high-degree service class.
            for current in sorted(frontier):
                rows = connection.execute(
                    f"SELECT e.from_node_id,e.to_node_id FROM edge e "
                    "JOIN node a ON a.node_id=e.from_node_id JOIN node b ON b.node_id=e.to_node_id "
                    f"WHERE e.status='active' AND a.status='active' AND b.status='active' "
                    f"AND e.edge_type IN ({type_slots}) AND (e.from_node_id=? OR e.to_node_id=?) "
                    "ORDER BY e.edge_type,e.from_node_id,e.to_node_id,e.edge_id LIMIT ?",
                    (*edge_types, current, current, max_nodes + 1),
                ).fetchall()
                if len(rows) > max_nodes:
                    truncated = True
                for row in rows:
                    for node_id in row:
                        if node_id in ids:
                            continue
                        if len(ids) >= max_nodes:
                            truncated = True
                            continue
                        ids.add(node_id)
                        next_frontier.add(node_id)
            frontier = next_frontier
        slots = ",".join("?" for _ in ids)
        ordered = tuple(sorted(ids))
        nodes = connection.execute(f"SELECT * FROM node WHERE node_id IN ({slots}) ORDER BY node_id", ordered).fetchall()
        edges = connection.execute(
            f"SELECT * FROM edge WHERE status='active' AND edge_type IN ({type_slots}) "
            f"AND from_node_id IN ({slots}) AND to_node_id IN ({slots}) ORDER BY edge_id LIMIT 5001",
            (*edge_types, *ordered, *ordered),
        ).fetchall()
        truncated |= len(edges) > 5000
        return {
            "schema_version": 1, "root_node_id": root_id,
            "metadata": {"source": "sqlite", "database_filename": database.name,
                         "snapshot_id": None, "depth": depth, "max_nodes": max_nodes,
                         "edge_types": list(edge_types), "truncated": truncated,
                         "exported_at": datetime.now(timezone.utc).isoformat(),
                         "scope": "bounded_subgraph", "full_source_files_included": False},
            "nodes": [_record(row) for row in nodes],
            "edges": [_record(row) for row in edges[:5000]],
        }
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--root", required=True, help="Exact node_id or qualified_name")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--depth", type=int, default=2)
    parser.add_argument("--max-nodes", type=int, default=300)
    parser.add_argument("--edge-types", nargs="+", default=DEFAULT_RELATIONS)
    args = parser.parse_args()
    try:
        graph = export_graph(args.db, args.root, depth=args.depth, max_nodes=args.max_nodes,
                             edge_types=tuple(args.edge_types))
        if args.output.resolve() == args.db.resolve():
            raise ValueError("output must not overwrite the source database")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.exit(1, f"ERROR: {error}\n")
    print(f"Exported {len(graph['nodes'])} nodes, {len(graph['edges'])} edges; truncated={graph['metadata']['truncated']}")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
