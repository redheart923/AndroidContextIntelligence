from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Literal, Mapping

from .fact_origin import fact_uri, parse_fact_uri


TYPED_FACT_KEYS: dict[str, tuple[str, ...]] = {
    "semantic_definition": ("definition_id",),
    "call_site": ("call_site_id",),
    "call_target": ("call_site_id", "callee_method_id", "relation_kind"),
    "program_value": ("value_id",),
    "dataflow_path": ("path_id",),
    "dataflow_step": ("path_id", "ordinal"),
    "security_trace": ("trace_id",),
    "security_trace_step": ("trace_id", "ordinal"),
    "extraction_evidence": ("evidence_id",),
    "fact_correction": ("correction_id",),
    "correction_application": ("correction_id", "run_id"),
}


def _delete_typed_fact(
    connection: sqlite3.Connection,
    table: str,
    identity: str,
) -> int:
    keys = TYPED_FACT_KEYS.get(table)
    if keys is None:
        return 0
    if len(keys) == 1:
        values: tuple[object, ...] = (identity,)
    else:
        parsed = json.loads(identity)
        if not isinstance(parsed, list) or len(parsed) != len(keys):
            raise ValueError(f"invalid composite fact identity for {table}")
        values = tuple(parsed)
    clause = " AND ".join(f"{key}=?" for key in keys)
    return connection.execute(
        f"DELETE FROM {table} WHERE {clause}", values
    ).rowcount


NODE_DEPENDENT_TABLES = (
    (
        "security_trace_step",
        ("trace_id", "ordinal"),
        (
            "trace_id", "call_site_id", "dataflow_path_id",
            "guard_call_site_id", "identity_call_site_id",
        ),
    ),
    (
        "security_trace",
        ("trace_id",),
        ("trace_id", "entry_method_id", "sink_call_site_id"),
    ),
    ("dataflow_step", ("path_id", "ordinal"), ("path_id", "value_id")),
    (
        "dataflow_path",
        ("path_id",),
        ("path_id", "source_value_id", "sink_value_id"),
    ),
    (
        "call_target",
        ("call_site_id", "callee_method_id", "relation_kind"),
        ("call_site_id", "callee_method_id"),
    ),
    ("call_site", ("call_site_id",), ("call_site_id", "caller_method_id")),
    ("program_value", ("value_id",), ("value_id", "owner_method_id")),
    (
        "semantic_definition",
        ("definition_id",),
        ("definition_id", "logical_method_id"),
    ),
)


def _delete_node_dependents(
    connection: sqlite3.Connection,
    node_ids: set[str],
) -> tuple[int, int]:
    if not node_ids:
        return 0, 0
    facts_removed = 0
    origins_removed = 0
    placeholders = ",".join("?" for _ in node_ids)
    values = tuple(sorted(node_ids))
    for table, identity_columns, reference_columns in NODE_DEPENDENT_TABLES:
        where = " OR ".join(
            f"{column} IN ({placeholders})" for column in reference_columns
        )
        parameters = values * len(reference_columns)
        columns = ",".join(identity_columns)
        rows = connection.execute(
            f"SELECT rowid,{columns} FROM {table} WHERE {where}",
            parameters,
        ).fetchall()
        for row in rows:
            identity_values = tuple(row[1:])
            identity = (
                str(identity_values[0])
                if len(identity_values) == 1
                else json.dumps(
                    list(identity_values),
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
            origins_removed += connection.execute(
                "DELETE FROM fact_origin WHERE fact_uri=?",
                (fact_uri(table, identity),),
            ).rowcount
            facts_removed += connection.execute(
                f"DELETE FROM {table} WHERE rowid=?", (row[0],)
            ).rowcount
    return facts_removed, origins_removed


@dataclass(frozen=True)
class OriginSelector:
    capability: str
    repository: str | None = None
    relative_path: str | None = None
    input_hash: str | None = None


@dataclass(frozen=True)
class RevokeReport:
    origins_removed: int
    facts_removed: int
    shared_facts_retained: int
    recomputed_logical_symbols: int


@dataclass(frozen=True)
class OriginCapabilityCoverage:
    capability: str
    status: Literal["complete", "incomplete"]
    owned_fact_count: int
    unowned_fact_count: int


@dataclass(frozen=True)
class OriginCoverageReport:
    capabilities: Mapping[str, OriginCapabilityCoverage]


def _selector_clause(selector: OriginSelector) -> tuple[str, tuple[str, ...]]:
    clauses = ["capability=?"]
    values = [selector.capability]
    for column in ("repository", "relative_path", "input_hash"):
        value = getattr(selector, column)
        if value is not None:
            clauses.append(f"{column}=?")
            values.append(value)
    return " AND ".join(clauses), tuple(values)


def _recompute_logical_symbols(
    connection: sqlite3.Connection,
    logical_ids: set[str],
) -> int:
    count = 0
    for logical_id in sorted(logical_ids):
        row = connection.execute(
            "SELECT properties_json FROM node WHERE node_id=?",
            (logical_id,),
        ).fetchone()
        if row is None:
            continue
        definitions = connection.execute(
            """
            SELECT definition.properties_json
            FROM edge link
            JOIN node definition ON definition.node_id=link.from_node_id
            WHERE link.edge_type='DEFINES_SYMBOL' AND link.to_node_id=?
            """,
            (logical_id,),
        ).fetchall()
        repositories = {
            json.loads(raw).get("repository") for (raw,) in definitions
        }
        properties = json.loads(row[0])
        properties.update(
            definition_count=len(definitions),
            definition_repository_count=len(repositories),
            definition_resolution=(
                "ambiguous" if len(repositories) > 1
                else "unique" if definitions
                else "unresolved"
            ),
        )
        connection.execute(
            "UPDATE node SET properties_json=? WHERE node_id=?",
            (
                json.dumps(properties, ensure_ascii=False, sort_keys=True),
                logical_id,
            ),
        )
        count += 1
    return count


def revoke_origins(
    connection: sqlite3.Connection,
    selectors: Iterable[OriginSelector],
) -> RevokeReport:
    connection.execute("SAVEPOINT revoke_origins")
    try:
        affected: set[str] = set()
        origins_removed = 0
        for selector in selectors:
            clause, values = _selector_clause(selector)
            rows = connection.execute(
                f"SELECT fact_uri FROM fact_origin WHERE {clause}",
                values,
            ).fetchall()
            affected.update(str(row[0]) for row in rows)
            cursor = connection.execute(
                f"DELETE FROM fact_origin WHERE {clause}",
                values,
            )
            origins_removed += cursor.rowcount

        orphaned = {
            uri
            for uri in affected
            if connection.execute(
                "SELECT 1 FROM fact_origin WHERE fact_uri=? LIMIT 1",
                (uri,),
            ).fetchone() is None
        }
        shared_retained = len(affected - orphaned)
        edge_ids = {
            identity for uri in orphaned
            for table, identity in [parse_fact_uri(uri)] if table == "edge"
        }
        node_ids = {
            identity for uri in orphaned
            for table, identity in [parse_fact_uri(uri)] if table == "node"
        }
        node_ids -= {
            str(row[0])
            for row in connection.execute(
                "SELECT node_id FROM node WHERE node_type='GRAPH_BUILD'"
            )
        }
        typed_facts = [
            (table, identity)
            for uri in orphaned
            for table, identity in [parse_fact_uri(uri)]
            if table not in {"node", "edge"}
        ]
        logical_ids = {
            str(row[0])
            for node_id in node_ids
            for row in connection.execute(
                "SELECT to_node_id FROM edge "
                "WHERE edge_type='DEFINES_SYMBOL' AND from_node_id=?",
                (node_id,),
            )
        }
        if node_ids:
            placeholders = ",".join("?" for _ in node_ids)
            dependent_edges = connection.execute(
                f"SELECT edge_id FROM edge WHERE from_node_id IN ({placeholders}) "
                f"OR to_node_id IN ({placeholders})",
                tuple(node_ids) + tuple(node_ids),
            ).fetchall()
            edge_ids.update(str(row[0]) for row in dependent_edges)
        facts_removed, dependent_origins = _delete_node_dependents(
            connection, node_ids
        )
        origins_removed += dependent_origins
        typed_order = {name: index for index, name in enumerate((
            "security_trace_step", "security_trace", "dataflow_step",
            "dataflow_path", "call_target", "call_site", "program_value",
            "semantic_definition", "extraction_evidence",
            "correction_application", "fact_correction",
        ))}
        for table, identity in sorted(
            typed_facts,
            key=lambda item: typed_order.get(item[0], len(typed_order)),
        ):
            facts_removed += _delete_typed_fact(connection, table, identity)
        for edge_id in sorted(edge_ids):
            connection.execute(
                "DELETE FROM fact_origin WHERE fact_uri=?",
                (f"fact://edge/{__import__('urllib.parse').parse.quote(edge_id, safe='')}",),
            )
            facts_removed += connection.execute(
                "DELETE FROM edge WHERE edge_id=?", (edge_id,)
            ).rowcount
        for node_id in sorted(node_ids):
            facts_removed += connection.execute(
                "DELETE FROM node WHERE node_id=?", (node_id,)
            ).rowcount
        recomputed = _recompute_logical_symbols(connection, logical_ids)
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise sqlite3.IntegrityError(
                f"foreign-key violations after origin revoke: {violations[:5]}"
            )
        connection.execute("RELEASE SAVEPOINT revoke_origins")
        return RevokeReport(
            origins_removed,
            facts_removed,
            shared_retained,
            recomputed,
        )
    except Exception:
        connection.execute("ROLLBACK TO SAVEPOINT revoke_origins")
        connection.execute("RELEASE SAVEPOINT revoke_origins")
        raise


def validate_origin_coverage(
    database: Path,
    required_capabilities: Iterable[str],
) -> OriginCoverageReport:
    result: dict[str, OriginCapabilityCoverage] = {}
    with sqlite3.connect(database) as connection:
        for capability in sorted(set(required_capabilities)):
            owned = int(
                connection.execute(
                    "SELECT COUNT(DISTINCT fact_uri) FROM fact_origin "
                    "WHERE capability=?",
                    (capability,),
                ).fetchone()[0]
            )
            extractors = tuple(
                str(row[0])
                for row in connection.execute(
                    "SELECT DISTINCT extractor FROM fact_origin "
                    "WHERE capability=?",
                    (capability,),
                )
            )
            unowned = 0
            if extractors:
                placeholders = ",".join("?" for _ in extractors)
                for table, identity in (("node", "node_id"), ("edge", "edge_id")):
                    fact_ids = tuple(
                        str(row[0])
                        for row in connection.execute(
                            f"SELECT {identity} FROM {table} "
                            f"WHERE extractor IN ({placeholders})",
                            extractors,
                        )
                    )
                    owned_uris = {
                        str(row[0])
                        for row in connection.execute(
                            "SELECT fact_uri FROM fact_origin WHERE capability=?",
                            (capability,),
                        )
                    }
                    unowned += sum(
                        fact_uri(table, item) not in owned_uris
                        for item in fact_ids
                    )
            status: Literal["complete", "incomplete"] = (
                "complete" if owned > 0 and unowned == 0 else "incomplete"
            )
            result[capability] = OriginCapabilityCoverage(
                capability, status, owned, unowned
            )
    return OriginCoverageReport(result)
