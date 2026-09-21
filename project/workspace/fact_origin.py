from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Mapping
from urllib.parse import quote, unquote_to_bytes

from .snapshot import InputIdentity, SourceSnapshot


ALLOWED_FACT_TABLES = frozenset(
    {
        "node",
        "edge",
        "semantic_definition",
        "call_site",
        "call_target",
        "program_value",
        "dataflow_path",
        "dataflow_step",
        "security_trace",
        "security_trace_step",
        "fact_correction",
        "correction_application",
    }
)
FACT_URI = re.compile(r"^fact://(?P<table>[a-z][a-z0-9_]*)/(?P<identity>.+)$")
HEX_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class FactOriginError(ValueError):
    pass


@dataclass(frozen=True)
class FactOrigin:
    fact_uri: str
    fact_kind: str
    capability: str
    repository: str
    relative_path: str
    input_hash: str
    extractor: str
    extractor_version: str
    semantic_profile_version: str
    source_revision: str | None
    evidence_kind: str
    details: Mapping[str, object]


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def fact_uri(table: str, identity: str) -> str:
    if table not in ALLOWED_FACT_TABLES:
        raise FactOriginError(f"unsupported fact table: {table}")
    if not identity:
        raise FactOriginError("fact identity must not be empty")
    return f"fact://{table}/{quote(identity, safe='', encoding='utf-8')}"


def parse_fact_uri(uri: str) -> tuple[str, str]:
    match = FACT_URI.fullmatch(uri)
    if match is None or match.group("table") not in ALLOWED_FACT_TABLES:
        raise FactOriginError(f"invalid fact URI: {uri}")
    encoded = match.group("identity")
    if re.search(r"%(?![0-9A-Fa-f]{2})", encoded):
        raise FactOriginError(f"invalid fact URI: {uri}")
    try:
        identity = unquote_to_bytes(encoded).decode("utf-8")
    except UnicodeDecodeError as error:
        raise FactOriginError(f"invalid fact URI: {uri}") from error
    if not identity:
        raise FactOriginError(f"invalid fact URI: {uri}")
    return match.group("table"), identity


def _require_text(name: str, value: str) -> None:
    if not value:
        raise FactOriginError(f"{name} must not be empty")


def record_origin(connection: sqlite3.Connection, origin: FactOrigin) -> None:
    table, _ = parse_fact_uri(origin.fact_uri)
    if origin.fact_kind != table:
        raise FactOriginError(
            f"fact kind {origin.fact_kind!r} does not match URI table {table!r}"
        )
    for name in (
        "fact_kind",
        "capability",
        "repository",
        "relative_path",
        "extractor",
        "extractor_version",
        "semantic_profile_version",
        "evidence_kind",
    ):
        _require_text(name, str(getattr(origin, name)))
    if HEX_SHA256.fullmatch(origin.input_hash) is None:
        raise FactOriginError("input_hash must be a lowercase SHA-256 digest")
    connection.execute(
        """
        INSERT INTO fact_origin(
          fact_uri, fact_kind, capability, repository, relative_path,
          input_hash, extractor, extractor_version,
          semantic_profile_version, source_revision, evidence_kind,
          details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(
          fact_uri, capability, repository, relative_path,
          extractor, extractor_version, semantic_profile_version
        ) DO UPDATE SET
          fact_kind=excluded.fact_kind,
          input_hash=excluded.input_hash,
          source_revision=excluded.source_revision,
          evidence_kind=excluded.evidence_kind,
          details_json=excluded.details_json
        """,
        (
            origin.fact_uri,
            origin.fact_kind,
            origin.capability,
            origin.repository,
            origin.relative_path,
            origin.input_hash,
            origin.extractor,
            origin.extractor_version,
            origin.semantic_profile_version,
            origin.source_revision,
            origin.evidence_kind,
            _canonical_json(dict(origin.details)),
        ),
    )


def _identity_fingerprint(
    identities: tuple[InputIdentity, ...],
    *kinds: str,
) -> str:
    values = [
        asdict(item)
        for item in identities
        if item.kind in frozenset(kinds)
    ]
    return hashlib.sha256(_canonical_json(values).encode("utf-8")).hexdigest()


def write_snapshot_rows(
    connection: sqlite3.Connection,
    snapshot: SourceSnapshot,
    *,
    build_id: str,
    parent_snapshot_id: str | None,
    semantic_fingerprint: str,
    status: str,
) -> None:
    if HEX_SHA256.fullmatch(semantic_fingerprint) is None:
        raise FactOriginError(
            "semantic_fingerprint must be a lowercase SHA-256 digest"
        )
    properties = {
        "repositories": [asdict(item) for item in snapshot.repositories],
        "input_identities": [asdict(item) for item in snapshot.input_identities],
        "full_aosp_coverage": snapshot.full_aosp_coverage,
        "snapshot_schema_version": snapshot.schema_version,
    }
    connection.execute(
        """
        INSERT INTO source_snapshot(
          snapshot_id, parent_snapshot_id, build_id, analysis_scope,
          platform_identity, schema_fingerprint, config_fingerprint,
          parser_fingerprint, correction_fingerprint,
          build_input_fingerprint, semantic_fingerprint, status,
          created_at, properties_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(snapshot_id) DO UPDATE SET
          parent_snapshot_id=excluded.parent_snapshot_id,
          build_id=excluded.build_id,
          semantic_fingerprint=excluded.semantic_fingerprint,
          status=excluded.status,
          properties_json=excluded.properties_json
        """,
        (
            snapshot.snapshot_id,
            parent_snapshot_id,
            build_id,
            snapshot.analysis_scope,
            snapshot.platform_identity,
            _identity_fingerprint(snapshot.input_identities, "migration"),
            _identity_fingerprint(snapshot.input_identities, "config"),
            _identity_fingerprint(snapshot.input_identities, "parser_profile", "platform"),
            _identity_fingerprint(snapshot.input_identities, "correction"),
            _identity_fingerprint(snapshot.input_identities, "build_input"),
            semantic_fingerprint,
            status,
            datetime.now(timezone.utc).isoformat(),
            _canonical_json(properties),
        ),
    )
    connection.executemany(
        """
        INSERT INTO source_file_state(
          snapshot_id, repository, relative_path, workspace_path, language,
          content_hash, size_bytes, source_revision, properties_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}')
        ON CONFLICT(snapshot_id, repository, relative_path) DO UPDATE SET
          workspace_path=excluded.workspace_path,
          language=excluded.language,
          content_hash=excluded.content_hash,
          size_bytes=excluded.size_bytes,
          source_revision=excluded.source_revision
        """,
        (
            (
                snapshot.snapshot_id,
                item.repository,
                item.relative_path,
                item.workspace_path,
                item.language,
                item.content_hash,
                item.size_bytes,
                item.source_revision,
            )
            for item in snapshot.files
        ),
    )
