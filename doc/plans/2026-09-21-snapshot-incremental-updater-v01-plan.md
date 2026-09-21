# Snapshot + Incremental Updater v0.1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add source snapshots and a provenance-owned incremental rebuild path that is atomically published and provably equivalent to a fresh full rebuild for the same inputs.

**Architecture:** Canonical source snapshots feed a conservative capability invalidation planner. The executor copies the live SQLite database into the existing staged build, revokes invalid `fact_origin` ownership, recomputes scheduled capabilities, validates the complete staged graph, and publishes through the existing journaled atomic publisher; unsupported or incomplete origin coverage falls back to a fresh full rebuild.

**Tech Stack:** Python 3.12, SQLite, pytest, Bash/WSL, Universal Ctags, Tree-sitter, existing CodeQL and typed-fact adapters.

**Spec:** `doc/designs/2026-09-21-snapshot-incremental-updater-v01-design.md`

## Global Constraints

- `project/` remains the canonical deployable payload; root `setup.sh` installs it into `/home/ts/android-context-intelligence`.
- The no-argument `scripts/rebuild_all.sh` behavior remains a fresh full rebuild; incremental execution requires `--incremental`.
- Live `data/android_context.db`, `data/workspace`, and `data/raw` are never mutated before all staged validation passes.
- SQLite copies use `Connection.backup()`; copying a DB/WAL pair with filesystem copy is prohibited.
- Every reused fact must have valid `fact_origin` coverage; an unproven reuse decision becomes capability full recompute or whole-build full fallback.
- Content SHA-256, not mtime, is the authoritative file-change signal.
- Ambiguous and unresolved evidence remains outside effective semantic views.
- Incremental correctness is accepted only when normalized incremental and fresh-full fingerprints match for the same source snapshot.
- Parser, grammar, semantic-profile, identity-codec, correction, schema and build-input changes participate in invalidation.
- Full AOSP acceptance remains literal `NOT RUN` until a complete source/build workspace is available.
- Every task begins with a failing test, ends with focused plus regression tests, and creates one reviewable Git commit.

## Review Focus

1. A repository-relative path with spaces, Unicode or `%` must round-trip through snapshot JSON and fact URIs without aliasing; Task 1 and Task 2 include codec tests.
2. A source file changing while its bytes are hashed must abort snapshot creation instead of publishing a mixed inventory; Task 1 includes a mutation test.
3. Removing one of two origins for a shared node must retain the node and its valid remaining edges; Task 3 includes shared-origin deletion tests.
4. A parser/profile version change with unchanged source bytes must invalidate exactly its declared capabilities; Task 4 includes version-only invalidation tests.
5. A crash after staging mutation but before publish must leave the live DB and live workspace reports byte-identical; Task 6 and Task 7 include failure injection tests.

---

## File Map

New focused modules:

```text
project/workspace/snapshot.py                 canonical source/input snapshot model
project/workspace/fact_origin.py              fact URI codec and ownership persistence
project/workspace/incremental_model.py        delta, task, plan and report dataclasses
project/workspace/incremental_planner.py      invalidation matrix and plan construction
project/workspace/incremental_executor.py     staging backup, revoke, recompute orchestration
project/workspace/incremental_validation.py   origin coverage and full-equivalence checks
project/workspace/build_lock.py               process-scoped rebuild mutual exclusion
project/storage/migrations/0005_snapshot_incremental.sql
project/tests/fixtures/incremental/            two-repository mutable fixture
```

Existing integration points:

```text
project/graph/writer.py
project/collectors/source/ctags_importer.py
project/collectors/source/java_inheritance_importer.py
project/collectors/binder/aidl_binder_importer.py
project/collectors/service/service_registration_importer.py
project/collectors/permission/materializer.py
project/collectors/facts/materializer.py
project/collectors/codeql/materializer.py
project/workspace/native_pipeline.py
project/workspace/correction_replay.py
project/workspace/provenance.py
project/workspace/build_publish.py
project/scripts/graph_fingerprint.py
project/scripts/rebuild_all.sh
```

## Task 1: Canonical Source Snapshot and Input Identity

**Files:**
- Create: `project/workspace/snapshot.py`
- Create: `project/tests/unit/test_snapshot.py`
- Modify: `project/workspace/revisions.py`
- Modify: `project/workspace/platform_identity.py`

**Interfaces:**
- Produces `SnapshotRepository(name: str, revision: str | None, revision_state: str, dirty: bool | None, include: tuple[str, ...], exclude: tuple[str, ...], languages: tuple[str, ...], inventory_hash: str)`.
- Produces `InputIdentity(kind: str, name: str, content_hash: str, properties: Mapping[str, object])` for config, migration, correction, parser/profile and optional build inputs.
- Produces `FileState(repository: str, relative_path: str, workspace_path: str, language: str, size_bytes: int, content_hash: str, source_revision: str | None)`.
- Produces `SourceSnapshot(schema_version: int, snapshot_id: str, analysis_scope: str, full_aosp_coverage: bool, platform_identity: str, repositories: tuple[SnapshotRepository, ...], files: tuple[FileState, ...], input_identities: tuple[InputIdentity, ...])`.
- Produces `collect_source_snapshot(plan: WorkspacePlan, *, source_config: Path, local_config: Path | None, parser_registry: Path, corrections_dir: Path, migrations_dir: Path, build_inputs: Path | None) -> SourceSnapshot`.
- Produces `write_snapshot(path: Path, snapshot: SourceSnapshot) -> None` and `load_snapshot(path: Path) -> SourceSnapshot`.
- Changes `source_inventory_digest(...)` to delegate file enumeration and hashing to the same canonical iterator used by snapshots.

- [ ] **Step 1: Write failing identity and round-trip tests**

```python
def test_snapshot_id_ignores_absolute_root_and_file_order(tmp_path: Path) -> None:
    left = fixture_workspace(tmp_path / "left", create_order=("B.java", "A.java"))
    right = fixture_workspace(tmp_path / "right", create_order=("A.java", "B.java"))
    assert collect(left).snapshot_id == collect(right).snapshot_id

def test_unicode_percent_and_space_paths_round_trip(tmp_path: Path) -> None:
    snapshot = collect(fixture_workspace(tmp_path, files={"src/权限 100%.java": b"class X {}"}))
    output = tmp_path / "source-snapshot.json"
    write_snapshot(output, snapshot)
    assert load_snapshot(output) == snapshot
```

- [ ] **Step 2: Add failing invalidation-input tests**

```python
def test_parser_and_correction_hashes_change_snapshot_id(tmp_path: Path) -> None:
    workspace = fixture_workspace(tmp_path)
    first = collect(workspace)
    workspace.parser_registry.write_text("[parsers.java]\nenabled=false\n", encoding="utf-8")
    second = collect(workspace)
    assert first.snapshot_id != second.snapshot_id

def test_source_mutation_during_hashing_is_rejected(tmp_path: Path, monkeypatch) -> None:
    workspace = fixture_workspace(tmp_path)
    monkeypatch.setattr(snapshot_module, "_read_stable_file", mutate_after_first_stat)
    with pytest.raises(SnapshotError, match="source changed while hashing"):
        collect(workspace)
```

- [ ] **Step 3: Run focused tests and verify the module is absent**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_snapshot.py
```

Expected: FAIL during import of `workspace.snapshot`.

- [ ] **Step 4: Implement canonical snapshot encoding**

Use canonical JSON without timestamps in the identity payload:

```python
def snapshot_fingerprint(payload: Mapping[str, object]) -> str:
    normalized = {key: value for key, value in payload.items() if key not in {"snapshot_id", "created_at"}}
    return hashlib.sha256(json.dumps(
        normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()

def _read_stable_file(path: Path) -> tuple[bytes, os.stat_result]:
    before = path.stat()
    content = path.read_bytes()
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (
        after.st_size, after.st_mtime_ns, after.st_ino
    ):
        raise SnapshotError(f"source changed while hashing: {path}")
    return content, after
```

Normalize repository-relative paths with `PurePosixPath`; reject absolute paths, `..` segments and duplicate `(repository, relative_path)` identities.

- [ ] **Step 5: Run focused and revision/provenance regression tests**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_snapshot.py tests/unit/test_provenance.py tests/unit/test_source_scope_validation.py
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add project/workspace/snapshot.py project/workspace/revisions.py project/workspace/platform_identity.py project/tests/unit/test_snapshot.py
git commit -m "feat(snapshot): add canonical source inventory"
```

## Task 2: Snapshot and Fact-Origin Schema

**Files:**
- Create: `project/storage/migrations/0005_snapshot_incremental.sql`
- Create: `project/workspace/fact_origin.py`
- Create: `project/tests/unit/test_fact_origin.py`
- Modify: `project/tests/unit/test_schema_migrations.py`
- Modify: `project/scripts/graph_fingerprint.py`

**Interfaces:**
- Produces `FactOrigin(fact_uri: str, fact_kind: str, capability: str, repository: str, relative_path: str, input_hash: str, extractor: str, extractor_version: str, semantic_profile_version: str, source_revision: str | None, evidence_kind: str, details: Mapping[str, object])`.
- Produces `fact_uri(table: str, identity: str) -> str` and `parse_fact_uri(uri: str) -> tuple[str, str]` using UTF-8 percent encoding.
- Produces `record_origin(connection: sqlite3.Connection, origin: FactOrigin) -> None`.
- Produces `write_snapshot_rows(connection: sqlite3.Connection, snapshot: SourceSnapshot, *, build_id: str, parent_snapshot_id: str | None, semantic_fingerprint: str, status: str) -> None`.
- Adds `source_snapshot`, `source_file_state`, `fact_origin`, `incremental_run`, and `incremental_task` exactly as defined by the design, with indexes on `(capability, repository, relative_path)` and `fact_uri`.

- [ ] **Step 1: Write failing migration and URI tests**

```python
def test_fact_uri_round_trips_reserved_characters() -> None:
    identity = "JAVA_METHOD:pkg.权限#run(java.lang.String 100%)"
    uri = fact_uri("node", identity)
    assert parse_fact_uri(uri) == ("node", identity)
    assert " " not in uri

def test_migration_creates_origin_indexes(database: Path) -> None:
    apply_migrations(database, MIGRATIONS)
    names = {row[1] for row in sqlite3.connect(database).execute("PRAGMA index_list(fact_origin)")}
    assert "idx_fact_origin_scope" in names
    assert "idx_fact_origin_uri" in names
```

- [ ] **Step 2: Write failing shared-origin and fingerprint tests**

```python
def test_record_origin_is_idempotent(connection: sqlite3.Connection) -> None:
    origin = sample_origin(relative_path="src/A.java")
    record_origin(connection, origin)
    record_origin(connection, origin)
    assert connection.execute("SELECT count(*) FROM fact_origin").fetchone()[0] == 1

def test_snapshot_timestamps_do_not_change_semantic_fingerprint(database: Path) -> None:
    first = graph_semantic_fingerprints(database)
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE source_snapshot SET created_at='2099-01-01'")
    assert graph_semantic_fingerprints(database) == first
```

- [ ] **Step 3: Run tests and verify missing migration/module failures**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_fact_origin.py tests/unit/test_schema_migrations.py tests/unit/test_graph_fingerprint.py
```

Expected: FAIL because migration 0005 and `workspace.fact_origin` do not exist.

- [ ] **Step 4: Implement schema and persistence helpers**

The migration must use foreign keys only where SQLite can enforce them. `fact_origin.fact_uri` is polymorphic and therefore validated by application code rather than a false FK. Add checks for non-empty capability, repository, relative path and 64-character input hashes.

Canonical URI implementation:

```python
from urllib.parse import quote, unquote

def fact_uri(table: str, identity: str) -> str:
    if table not in ALLOWED_FACT_TABLES:
        raise FactOriginError(f"unsupported fact table: {table}")
    return f"fact://{table}/{quote(identity, safe='')}"

def parse_fact_uri(uri: str) -> tuple[str, str]:
    match = FACT_URI.fullmatch(uri)
    if match is None:
        raise FactOriginError(f"invalid fact URI: {uri}")
    return match.group("table"), unquote(match.group("identity"))
```

- [ ] **Step 5: Run focused tests, the full migration chain and fingerprint regression**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_fact_origin.py tests/unit/test_schema_migrations.py tests/unit/test_graph_fingerprint.py
python -m pytest -q
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add project/storage/migrations/0005_snapshot_incremental.sql project/workspace/fact_origin.py project/tests/unit/test_fact_origin.py project/tests/unit/test_schema_migrations.py project/scripts/graph_fingerprint.py
git commit -m "feat(graph): add snapshot and fact origin schema"
```

## Task 3: Origin-Aware Writers, Materializers and Precise Revoke

**Files:**
- Modify: `project/graph/writer.py`
- Modify: `project/collectors/facts/materializer.py`
- Modify: `project/collectors/codeql/materializer.py`
- Modify: `project/collectors/permission/materializer.py`
- Create: `project/workspace/incremental_validation.py`
- Create: `project/tests/unit/test_origin_materialization.py`
- Create: `project/tests/unit/test_incremental_validation.py`
- Modify: `project/tests/unit/test_graph_writer_identity.py`

**Interfaces:**
- Adds `OriginContext(capability: str, repository: str, relative_path: str, input_hash: str, semantic_profile_version: str, evidence_kind: str)`.
- Produces `OriginSelector(capability: str, repository: str | None = None, relative_path: str | None = None, input_hash: str | None = None)`.
- Produces `RevokeReport(origins_removed: int, facts_removed: int, shared_facts_retained: int, recomputed_logical_symbols: int)`.
- Produces `OriginCapabilityCoverage(capability: str, status: Literal["complete", "incomplete"], owned_fact_count: int, unowned_fact_count: int)` and `OriginCoverageReport(capabilities: Mapping[str, OriginCapabilityCoverage])`.
- Changes `GraphWriter.upsert_node(node, *, origin: OriginContext | None = None) -> None` and `GraphWriter.upsert_edge(edge, *, origin: OriginContext | None = None) -> None`; existing calls remain source-compatible.
- Produces `revoke_origins(connection: sqlite3.Connection, selectors: Iterable[OriginSelector]) -> RevokeReport`.
- Produces `validate_origin_coverage(database: Path, required_capabilities: Iterable[str]) -> OriginCoverageReport`.

- [ ] **Step 1: Write failing writer-origin tests**

```python
def test_writer_records_node_and_edge_origins(database: Path) -> None:
    writer = GraphWriter(database)
    origin = OriginContext("native_symbols", "frameworks/base", "core/A.cpp", "a" * 64,
                           "native-symbols/v1", "source_declaration")
    writer.upsert_node(sample_node("N:a"), origin=origin)
    writer.upsert_node(sample_node("N:b"), origin=origin)
    writer.upsert_edge(Edge("CALLS", "N:a", "N:b"), origin=origin)
    writer.close()
    assert origin_count(database, "node") == 2
    assert origin_count(database, "edge") == 1
```

- [ ] **Step 2: Write failing precise-revoke tests**

```python
def test_revoking_one_shared_origin_keeps_fact(connection: sqlite3.Connection) -> None:
    insert_fact_with_origins(connection, "node", "JAVA_CLASS:demo.Shared", [origin("A.java"), origin("B.java")])
    report = revoke_origins(connection, [selector("A.java")])
    assert report.origins_removed == 1
    assert report.facts_removed == 0
    assert fact_exists(connection, "node", "JAVA_CLASS:demo.Shared")

def test_revoking_last_origin_removes_dependents_before_node(connection: sqlite3.Connection) -> None:
    insert_definition_graph(connection, source="Only.java")
    report = revoke_origins(connection, [selector("Only.java")])
    assert report.facts_removed > 0
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
```

- [ ] **Step 3: Run focused tests and verify signature/behavior failures**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_origin_materialization.py tests/unit/test_incremental_validation.py tests/unit/test_graph_writer_identity.py
```

Expected: FAIL because origin-aware writer and revoke APIs are absent.

- [ ] **Step 4: Implement transactional ownership recording and deletion**

`GraphWriter` must record origin in the same connection and transaction as the fact. Deletion order is derived from real schema FKs plus explicit node/edge relationships:

```python
DEPENDENT_TABLES = (
    "security_trace_step", "security_trace", "dataflow_step", "dataflow_path",
    "call_target", "call_site", "program_value", "semantic_definition",
    "extraction_evidence",
)

def revoke_origins(connection, selectors):
    connection.execute("SAVEPOINT revoke_origins")
    affected = delete_matching_origin_rows(connection, selectors)
    orphaned = find_fact_uris_without_origins(connection, affected)
    delete_typed_dependents(connection, orphaned, DEPENDENT_TABLES)
    delete_orphan_edges(connection, orphaned)
    delete_orphan_nodes(connection, orphaned)
    recompute_definition_metadata(connection, orphaned)
    assert_foreign_keys(connection)
    connection.execute("RELEASE SAVEPOINT revoke_origins")
```

Never delete `GRAPH_BUILD` through origin cleanup. Recompute `definition_count`, `definition_repository_count` and `definition_resolution` for logical symbols whose definitions changed.

- [ ] **Step 5: Add typed-materializer origin contexts**

Derive origin from each typed fact's evidence and source range:

```python
def origin_for_fact(fact: Fact, capability: str) -> OriginContext:
    return OriginContext(
        capability=capability,
        repository=fact.evidence.repository,
        relative_path=repository_relative_path(fact),
        input_hash=fact.evidence.content_fingerprint,
        semantic_profile_version=fact.evidence.semantic_profile_version,
        evidence_kind=fact.evidence.evidence_kind.value,
    )
```

CodeQL typed rows receive `fact_origin` entries using their run/source evidence even where writes do not go through `GraphWriter`.

- [ ] **Step 6: Run focused, correction, native, CodeQL and full tests**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_origin_materialization.py tests/unit/test_incremental_validation.py tests/unit/test_fact_corrections.py tests/unit/test_native_materializer.py tests/unit/test_codeql_call_materializer.py
python -m pytest -q
```

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add project/graph/writer.py project/collectors/facts/materializer.py project/collectors/codeql/materializer.py project/collectors/permission/materializer.py project/workspace/incremental_validation.py project/tests/unit/test_origin_materialization.py project/tests/unit/test_incremental_validation.py project/tests/unit/test_graph_writer_identity.py
git commit -m "feat(graph): track and revoke fact origins"
```

## Task 4: Delta Planner and Capability Invalidation Matrix

**Files:**
- Create: `project/workspace/incremental_model.py`
- Create: `project/workspace/incremental_planner.py`
- Create: `project/tests/unit/test_incremental_planner.py`
- Modify: `project/workspace/registry.py`
- Modify: `project/config/parser_registry.toml`

**Interfaces:**
- Produces `FileDelta(change: Literal["added", "modified", "deleted", "unchanged"], before: FileState | None, after: FileState | None)`.
- Produces `IncrementalTask(capability: str, scope_kind: Literal["file", "repository", "capability", "full_build"], repositories: tuple[str, ...], paths: tuple[str, ...], action: Literal["reuse", "recompute", "delete", "full_fallback"], reason_codes: tuple[str, ...])`.
- Produces `IncrementalPlan(schema_version: int, parent_snapshot_id: str | None, target_snapshot_id: str, execution_mode: Literal["incremental", "full_fallback"], deltas: tuple[FileDelta, ...], tasks: tuple[IncrementalTask, ...], fingerprint: str)`.
- Produces `build_incremental_plan(previous: SourceSnapshot | None, current: SourceSnapshot, registry: ParserRegistry, coverage: OriginCoverageReport) -> IncrementalPlan`.
- Registry adds explicit invalidation metadata: `incremental_scope`, `source_languages`, `dependency_capabilities`, and `semantic_profile_version`.

- [ ] **Step 1: Write failing file-delta tests**

```python
def test_path_move_is_delete_plus_add() -> None:
    before = snapshot(files=[file("src/Old.java", "a" * 64)])
    after = snapshot(files=[file("src/New.java", "a" * 64)])
    assert kinds(build_plan(before, after)) == [
        ("added", "src/New.java"), ("deleted", "src/Old.java")
    ]

def test_mtime_is_not_part_of_delta() -> None:
    before = snapshot(files=[file("A.java", "a" * 64)])
    after = snapshot(files=[file("A.java", "a" * 64)])
    assert build_plan(before, after).changed_file_count == 0
```

- [ ] **Step 2: Write failing invalidation tests for each matrix class**

```python
@pytest.mark.parametrize(("path", "expected"), [
    ("core/A.java", {"java_symbols", "java_inheritance", "aidl_binder", "service_registration", "permission_semantics"}),
    ("core/IThing.aidl", {"aidl_binder"}),
    ("permissions/platform.xml", {"permission_semantics"}),
    ("native/A.cpp", {"native_symbols", "jni_bindings"}),
    ("Android.bp", {"soong_build_graph", "native_symbols", "jni_bindings"}),
])
def test_change_routes_to_declared_capabilities(path: str, expected: set[str]) -> None:
    assert scheduled_capabilities(plan_for_modified(path)) == expected

def test_parser_version_only_invalidates_declared_capability() -> None:
    plan = plan_for_version_change("native-symbols/v1", "native-symbols/v2")
    assert task(plan, "native_symbols").reason_codes == ("semantic_profile_changed",)
```

- [ ] **Step 3: Add failing safety-fallback tests**

```python
def test_missing_origin_coverage_for_changed_capability_forces_full_fallback() -> None:
    plan = build_plan(changed_java_snapshot(), coverage=coverage(missing={"java_symbols"}))
    assert plan.execution_mode == "full_fallback"
    assert "origin_coverage_incomplete" in task(plan, "full_build").reason_codes

def test_schema_or_identity_codec_change_forces_full_fallback() -> None:
    assert build_plan(schema_changed()).execution_mode == "full_fallback"
```

- [ ] **Step 4: Run focused tests and verify missing planner failures**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_incremental_planner.py
```

Expected: FAIL during import.

- [ ] **Step 5: Implement deterministic planning and explain records**

Tasks sort by `(capability, scope_kind, repositories, paths, action)`. Reason codes use a closed set:

```python
REASON_CODES = {
    "first_snapshot", "source_added", "source_modified", "source_deleted",
    "repository_set_changed", "scope_changed", "parser_changed",
    "semantic_profile_changed", "schema_changed", "identity_codec_changed",
    "correction_changed", "build_input_changed", "dependency_invalidated",
    "origin_coverage_incomplete", "no_change",
}
```

Reject a registry entry whose incremental metadata references an unknown capability or language.

- [ ] **Step 6: Run planner, registry, coverage and full tests**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_incremental_planner.py tests/unit/test_workspace_v01.py tests/unit/test_coverage_validation.py
python -m pytest -q
```

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add project/workspace/incremental_model.py project/workspace/incremental_planner.py project/workspace/registry.py project/config/parser_registry.toml project/tests/unit/test_incremental_planner.py
git commit -m "feat(incremental): plan conservative capability updates"
```

## Task 5: Collector Origin Coverage and Capability Recompute Adapters

**Files:**
- Modify: `project/collectors/source/ctags_importer.py`
- Modify: `project/collectors/source/java_inheritance_importer.py`
- Modify: `project/collectors/binder/aidl_binder_importer.py`
- Modify: `project/collectors/service/service_registration_importer.py`
- Modify: `project/workspace/multi_aidl.py`
- Modify: `project/workspace/multi_service.py`
- Modify: `project/workspace/multi_permission.py`
- Modify: `project/workspace/native_pipeline.py`
- Create: `project/workspace/incremental_collectors.py`
- Create: `project/tests/unit/test_incremental_collectors.py`

**Interfaces:**
- Produces `CollectorRequest(capability: str, scope_kind: str, repositories: tuple[str, ...], paths: tuple[str, ...])`.
- Produces `CollectorExecutionContext(database: Path, workspace_plan: WorkspacePlan, snapshot: SourceSnapshot, raw_root: Path, build_inputs: Path | None)`.
- Produces `CollectorResult(capabilities: tuple[str, ...], observed_paths: tuple[str, ...], active_fact_count: int, candidate_count: int, diagnostic_count: int, status: Literal["complete", "degraded", "failed"])`.
- Produces `run_collector_request(request: CollectorRequest, context: CollectorExecutionContext) -> CollectorResult`.
- Each importer accepts `--origin-capability`, `--origin-input-map` or an equivalent in-process context so every active fact it creates has at least one origin.
- Capability-level adapters delete/recompute their entire origin scope; file-level adapters receive exact repository-relative paths.

- [ ] **Step 1: Write failing origin-coverage tests for every existing graph layer**

```python
@pytest.mark.parametrize("capability", [
    "java_symbols", "kotlin_symbols", "aidl_binder", "java_inheritance",
    "service_registration", "permission_semantics", "native_symbols",
    "jni_bindings", "soong_build_graph", "call_graph",
])
def test_fixture_facts_have_origin_coverage(capability: str, built_fixture: Path) -> None:
    report = validate_origin_coverage(built_fixture, [capability])
    assert report.capabilities[capability].status == "complete"
    assert report.capabilities[capability].unowned_fact_count == 0
```

- [ ] **Step 2: Write failing scope tests**

```python
def test_java_file_request_does_not_parse_unrelated_repository(tmp_path: Path) -> None:
    result = run_request(file_request("frameworks/base", "core/A.java"), fixture_context(tmp_path))
    assert result.observed_paths == ("frameworks/base/core/A.java",)

def test_aidl_request_is_promoted_to_capability_scope() -> None:
    request = normalize_request(file_request("frameworks/base", "core/IThing.aidl"))
    assert request.scope_kind == "capability"
    assert request.capability == "aidl_binder"
```

- [ ] **Step 3: Run focused tests and verify incomplete coverage**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_incremental_collectors.py tests/unit/test_incremental_validation.py
```

Expected: FAIL with unowned facts for at least the existing Java/AIDL/Service layers.

- [ ] **Step 4: Adapt importers without changing their public full-build behavior**

Use one origin-map schema for command-line importers:

```json
{
  "schema_version": 1,
  "capability": "java_symbols",
  "files": {
    "frameworks/base/core/A.java": {
      "repository": "frameworks/base",
      "relative_path": "core/A.java",
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    }
  }
}
```

For generated global links, record the implementation/declaration inputs that actually justify the edge. If an importer cannot identify a source input, emit a diagnostic and keep its capability coverage incomplete so the planner selects full fallback.

- [ ] **Step 5: Implement adapter dispatch**

```python
COLLECTORS: dict[str, CollectorAdapter] = {
    "java_symbols": JavaSymbolAdapter(),
    "kotlin_symbols": KotlinSymbolAdapter(),
    "aidl_binder": AidlBinderAdapter(),
    "java_inheritance": JavaInheritanceAdapter(),
    "service_registration": ServiceRegistrationAdapter(),
    "permission_semantics": PermissionAdapter(),
    "native_symbols": NativePipelineAdapter(),
    "jni_bindings": NativePipelineAdapter(),
    "soong_build_graph": NativePipelineAdapter(),
    "call_graph": CodeqlAdapter(),
}
```

The native adapter may combine several requested native capabilities into one pipeline invocation, but its result must report each capability separately.

- [ ] **Step 6: Run all importer, materializer, origin and full regression tests**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_incremental_collectors.py tests/unit/test_aidl_binder_importer.py tests/unit/test_service_registration_importer.py tests/unit/test_permission_materializer.py tests/unit/test_native_materializer.py
python -m pytest -q
```

Expected: PASS with complete origin coverage for the fixture capabilities.

- [ ] **Step 7: Commit**

```bash
git add project/collectors/source project/collectors/binder project/collectors/service project/workspace/multi_aidl.py project/workspace/multi_service.py project/workspace/multi_permission.py project/workspace/native_pipeline.py project/workspace/incremental_collectors.py project/tests/unit/test_incremental_collectors.py
git commit -m "feat(incremental): adapt graph collectors for owned recompute"
```

## Task 6: Staged Incremental Executor and Atomic Pipeline Integration

**Files:**
- Create: `project/workspace/incremental_executor.py`
- Create: `project/workspace/build_lock.py`
- Create: `project/tests/unit/test_incremental_executor.py`
- Modify: `project/workspace/build_publish.py`
- Modify: `project/workspace/correction_replay.py`
- Modify: `project/workspace/provenance.py`
- Modify: `project/workspace/source_scope_validation.py`
- Modify: `project/scripts/rebuild_all.sh`
- Modify: `project/tests/unit/test_build_publish.py`

**Interfaces:**
- Produces `IncrementalContext(data_root: Path, batch: BuildBatch, plan: IncrementalPlan, previous_snapshot: SourceSnapshot | None, current_snapshot: SourceSnapshot, workspace_plan: WorkspacePlan, collector_context: CollectorExecutionContext, collectors: Mapping[str, CollectorAdapter], corrections_dir: Path)` with a `live_database` property resolving `data_root / "android_context.db"`.
- Produces `IncrementalReport(parent_snapshot_id: str | None, target_snapshot_id: str, execution_mode: str, fallback_reason: str | None, added_file_count: int, modified_file_count: int, deleted_file_count: int, unchanged_file_count: int, scheduled_task_count: int, reused_task_count: int, recomputed_task_count: int, deleted_task_count: int, origins_removed: int, origins_added: int, shared_facts_retained: int, facts_removed: int, correction_counts: Mapping[str, int], before_fingerprints: Mapping[str, str], after_fingerprints: Mapping[str, str], timings: Mapping[str, float])`.
- Produces `BuildLock(path: Path, build_id: str, acquired_at: str)` and `BuildLockError`.
- Produces `execute_incremental(context: IncrementalContext) -> IncrementalReport`.
- Adds `backup_live_database(batch: BuildBatch) -> None` to `build_publish`; it calls SQLite `Connection.backup()` and refuses a missing/unverified live DB.
- Produces `acquire_build_lock(data_root: Path, build_id: str) -> ContextManager[BuildLock]`; Linux/WSL uses an advisory `fcntl.flock` held for the complete rebuild process, so a process crash releases the lock without treating a stale lock file as proof of a running build.
- CLI adds `--incremental`, `--force-full`, `--explain-incremental`, and `--verify-incremental`; `--incremental` and `--force-full` are mutually exclusive.

- [ ] **Step 1: Write failing backup and no-op tests**

```python
def test_backup_live_database_includes_committed_wal(tmp_path: Path) -> None:
    live, batch = wal_database_and_batch(tmp_path)
    backup_live_database(batch)
    assert query(batch.database, "SELECT value FROM sample") == [("wal-value",)]

def test_noop_incremental_schedules_no_collectors(context: IncrementalContext) -> None:
    report = execute_incremental(context_for_identical_snapshot(context))
    assert report.scheduled_task_count == 0
    assert report.before_fingerprints == report.after_fingerprints
```

- [ ] **Step 2: Write failing mutation and fallback tests**

```python
def test_incremental_collector_failure_preserves_live_database(context: IncrementalContext) -> None:
    before = sha256(context.live_database)
    failing = replace(
        context,
        collectors={**context.collectors, "java_symbols": failing_collector("injected")},
    )
    with pytest.raises(IncrementalExecutionError, match="injected"):
        execute_incremental(failing)
    assert sha256(context.live_database) == before

def test_incomplete_coverage_uses_fresh_full_staging(context: IncrementalContext) -> None:
    report = execute_incremental(context_with_incomplete_coverage(context))
    assert report.execution_mode == "full_fallback"
    assert report.fallback_reason == "origin_coverage_incomplete"

def test_second_rebuild_cannot_acquire_live_build_lock(tmp_path: Path) -> None:
    with acquire_build_lock(tmp_path, "build-one"):
        with pytest.raises(BuildLockError, match="another rebuild holds"):
            with acquire_build_lock(tmp_path, "build-two"):
                raise AssertionError("unreachable")
```

- [ ] **Step 3: Run focused tests and verify missing executor failures**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_incremental_executor.py tests/unit/test_build_publish.py
```

Expected: FAIL during import or missing CLI options.

- [ ] **Step 4: Implement staged execution**

Executor order is fixed:

```python
def execute_incremental(context: IncrementalContext) -> IncrementalReport:
    backup_live_database(context.batch)
    with sqlite3.connect(context.batch.database) as connection:
        begin_incremental_run(connection, context)
        revoke_report = revoke_for_plan(connection, context.plan)
        collector_reports = run_scheduled_collectors(context)
        replay_corrections(context.batch.database, context.corrections_dir)
        validate_origin_coverage(context.batch.database, context.plan.required_capabilities)
        validate_all_graph_gates(context.batch.database)
        complete_incremental_run(connection, context, revoke_report, collector_reports)
    assert_source_snapshot_stable(context.current_snapshot, context.workspace_plan)
    return write_incremental_report(context)
```

Any exception is routed through existing `build_publish fail`; it must not call `publish`. `rebuild_all.sh` acquires the advisory lock before `build_publish recover` and releases it only after publish or failure cleanup completes. The lock metadata is diagnostic only; lock ownership is determined by the held OS lock, never by PID text or file existence.

- [ ] **Step 5: Integrate shell options and reports**

`rebuild_all.sh` must:

1. build the current snapshot before import;
2. load the published parent snapshot only from live `data/workspace/source-snapshot.json`;
3. write plan/report only under staged workspace;
4. preserve the existing full path byte-for-byte when no incremental flag is supplied;
5. include snapshot, plan and report hashes in provenance and build manifest;
6. print explain rows from the plan without changing the plan.

- [ ] **Step 6: Run unit, shell syntax, atomic and full tests**

Run:

```bash
cd project
python -m pytest -q tests/unit/test_incremental_executor.py tests/unit/test_build_publish.py tests/unit/test_provenance.py
python -m pytest -q tests/integration/test_atomic_rebuild.py tests/integration/test_native_atomic_rebuild.py tests/integration/test_codeql_atomic_rebuild.py
bash -n scripts/rebuild_all.sh
python -m pytest -q
```

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add project/workspace/incremental_executor.py project/workspace/build_lock.py project/workspace/build_publish.py project/workspace/correction_replay.py project/workspace/provenance.py project/workspace/source_scope_validation.py project/scripts/rebuild_all.sh project/tests/unit/test_incremental_executor.py project/tests/unit/test_build_publish.py
git commit -m "feat(pipeline): execute atomic incremental rebuilds"
```

## Task 7: Full-Rebuild Oracle, Drift Reports and Failure Matrix

**Files:**
- Modify: `project/workspace/incremental_validation.py`
- Create: `project/tests/integration/test_incremental_rebuild.py`
- Create: `project/tests/fixtures/incremental/repo-a/src/A.java`
- Create: `project/tests/fixtures/incremental/repo-a/core/IThing.aidl`
- Create: `project/tests/fixtures/incremental/repo-a/Android.bp`
- Create: `project/tests/fixtures/incremental/repo-b/src/B.kt`
- Create: `project/tests/fixtures/incremental/repo-b/permissions/privapp-permissions.xml`
- Create: `project/queries/incremental_run_summary.sql`
- Modify: `project/scripts/graph_diff.py`

**Interfaces:**
- Produces `compare_incremental_to_full(incremental_db: Path, full_db: Path, incremental_reports: Path, full_reports: Path) -> DriftReport`.
- Produces `FingerprintDifference(group: str, incremental: str | None, full: str | None)` and `RowDifference(group: str, fact_uri: str, incremental_hash: str | None, full_hash: str | None)`.
- Produces `DriftReport(status: Literal["matched", "drift"], fingerprint_differences: Mapping[str, FingerprintDifference], row_differences: tuple[RowDifference, ...], coverage_differences: tuple[str, ...])`.
- `--verify-incremental` builds an isolated fresh-full oracle under the same staged root and refuses publication on drift.

- [ ] **Step 1: Write the failing scenario matrix**

```python
@pytest.mark.parametrize("mutation", [
    "no_change", "add_java", "modify_semantics", "format_only", "delete_unique",
    "delete_shared_origin", "cross_repo_relink", "parser_version", "stale_correction",
])
def test_incremental_matches_fresh_full(project: Path, mutation: str) -> None:
    baseline = full_build(project)
    apply_mutation(project, mutation)
    incremental = incremental_build(project, verify=True)
    oracle = isolated_full_build(project)
    assert incremental.snapshot_id == oracle.snapshot_id
    assert compare_incremental_to_full(incremental.db, oracle.db,
                                       incremental.workspace, oracle.workspace).status == "matched"
```

- [ ] **Step 2: Write failure-injection tests**

```python
@pytest.mark.parametrize("failure", [
    "collector", "origin_validation", "foreign_key", "source_mutation",
    "correction_replay", "fingerprint", "publish_prepare",
])
def test_incremental_failure_preserves_all_live_outputs(project: Path, failure: str) -> None:
    before = live_tree_hashes(project / "data")
    result = incremental_build(project, inject_failure=failure, check=False)
    assert result.returncode != 0
    assert live_tree_hashes(project / "data") == before
```

- [ ] **Step 3: Run integration tests and verify missing oracle behavior**

Run:

```bash
cd project
python -m pytest -q tests/integration/test_incremental_rebuild.py
```

Expected: FAIL because verification and drift reporting are not implemented.

- [ ] **Step 4: Implement normalized equivalence checking**

Compare all groups returned by `graph_semantic_fingerprints`, then produce row-level evidence only for differing groups. Ignore build IDs and timestamps; do not ignore source scope, effective facts, correction status, capability status or origin ownership.

```python
def compare_incremental_to_full(incremental_db, full_db, incremental_reports, full_reports):
    left = graph_semantic_fingerprints(incremental_db)
    right = graph_semantic_fingerprints(full_db)
    differences = {name: FingerprintDifference(name, left.get(name), right.get(name))
                   for name in sorted(left.keys() | right.keys())
                   if left.get(name) != right.get(name)}
    return DriftReport("drift" if differences else "matched", differences,
                       row_diff(incremental_db, full_db, differences),
                       coverage_diff(incremental_reports, full_reports))
```

- [ ] **Step 5: Add report and query assertions**

Verify `incremental-report.json` contains exact counts for reused, recomputed, deleted, shared-retained and correction states. Verify `incremental_run_summary.sql` excludes incomplete runs by default and can display a selected failed run for audit.

- [ ] **Step 6: Run integration suite twice and full regressions**

Run:

```bash
cd project
python -m pytest -q tests/integration/test_incremental_rebuild.py
python -m pytest -q tests/integration/test_incremental_rebuild.py
python -m pytest -q
git diff --check
```

Expected: PASS twice with identical fingerprints.

- [ ] **Step 7: Commit**

```bash
git add project/workspace/incremental_validation.py project/tests/integration/test_incremental_rebuild.py project/tests/fixtures/incremental project/queries/incremental_run_summary.sql project/scripts/graph_diff.py
git commit -m "test(incremental): verify full rebuild equivalence"
```

## Task 8: Canonical Documentation, Deployment and WSL Acceptance

**Files:**
- Modify: `README.md`
- Modify: `project/README.md`
- Modify: `project/INSTALLATION_MANIFEST.txt`
- Modify: `scripts/project_payload.py`
- Modify: `tests/test_documentation_contract.py`
- Modify: `tests/test_project_payload.py`
- Modify: `tests/test_install_project.py`
- Create: `doc/reviews/2026-09-21-snapshot-incremental-updater-v01-acceptance.md`
- Modify: `doc/README.md`

**Interfaces:**
- Documents `--incremental`, `--force-full`, `--explain-incremental`, `--verify-incremental`, report locations, fallback reasons, recovery and exact acceptance boundaries.
- Installer carries migration, workspace modules, query and fixture code; it excludes generated snapshots, plans, reports, DBs, history, local configuration and caches.

- [ ] **Step 1: Write failing documentation and payload contract tests**

```python
def test_readme_documents_incremental_safety_contract() -> None:
    text = Path("project/README.md").read_text(encoding="utf-8")
    for term in ("--incremental", "--force-full", "--verify-incremental",
                 "source-snapshot.json", "full_fallback", "Connection.backup"):
        assert term in text

def test_payload_contains_incremental_runtime_but_not_generated_state() -> None:
    payload = set(canonical_payload_paths(ROOT))
    assert "workspace/incremental_executor.py" in payload
    assert "storage/migrations/0005_snapshot_incremental.sql" in payload
    assert not any("source-snapshot.json" in path for path in payload)
```

- [ ] **Step 2: Run root tests and verify documentation assertions fail**

Run:

```bash
python -m pytest -q tests/test_documentation_contract.py tests/test_project_payload.py tests/test_install_project.py
```

Expected: FAIL on missing documentation/payload entries.

- [ ] **Step 3: Update canonical documentation and installer manifest**

Document these operator flows exactly:

```bash
cd /home/ts/android-context-intelligence
source .venv/bin/activate
./scripts/rebuild_all.sh
./scripts/rebuild_all.sh --incremental --explain-incremental
./scripts/rebuild_all.sh --incremental --verify-incremental
./scripts/rebuild_all.sh --force-full
sqlite3 -header -column data/android_context.db < queries/incremental_run_summary.sql
```

Explain that first incremental use and incomplete origin coverage may report `full_fallback`; this is correctness-preserving behavior, not a successful partial reuse claim.

- [ ] **Step 4: Run all repository verification gates**

Run:

```bash
python -m pytest -q
cd project
python -m pytest -q
bash -n scripts/rebuild_all.sh
cd ..
bash -n setup.sh
git diff --check
```

Expected: root and project suites PASS; shell and diff checks exit zero.

- [ ] **Step 5: Deploy to WSL and run partial-source acceptance**

Run from the canonical repository root:

```bash
AOSP_ROOT=/home/ts/aosp \
PROJECT_ROOT=/home/ts/android-context-intelligence \
bash ./setup.sh --upgrade

cd /home/ts/android-context-intelligence
source .venv/bin/activate
./scripts/rebuild_all.sh --force-full --retain-history
./scripts/rebuild_all.sh --incremental --explain-incremental
./scripts/rebuild_all.sh --incremental --verify-incremental
sqlite3 data/android_context.db 'PRAGMA foreign_key_check;'
sqlite3 -header -column data/android_context.db < queries/incremental_run_summary.sql
```

Record exact commands, commit, snapshot IDs, fingerprints, task counts, elapsed time and outputs in the acceptance document. If the available WSL source is partial, label it `WSL partial-source: PASS` and keep `Full AOSP: NOT RUN`.

- [ ] **Step 6: Verify setup lifecycle and clean Git state**

Run:

```bash
PROJECT_ROOT=/home/ts/android-context-intelligence bash ./setup.sh --verify-only
git status --short
```

Expected: setup verification PASS; only intended acceptance/documentation files are modified before commit.

- [ ] **Step 7: Commit**

```bash
git add README.md project/README.md project/INSTALLATION_MANIFEST.txt scripts/project_payload.py tests/test_documentation_contract.py tests/test_project_payload.py tests/test_install_project.py doc/README.md doc/reviews/2026-09-21-snapshot-incremental-updater-v01-acceptance.md
git commit -m "docs: accept snapshot incremental updater v0.1"
```

## Final Review and Integration

- [ ] Compare every section of the design with Tasks 1–8 and record any literal `NOT RUN` boundary in the acceptance document.
- [ ] Run root `python -m pytest -q` and project `python -m pytest -q` from clean checkout state.
- [ ] Run `git diff --check`, `bash -n setup.sh`, and `bash -n project/scripts/rebuild_all.sh`.
- [ ] Run `PROJECT_ROOT=/home/ts/android-context-intelligence bash setup.sh --verify-only` in WSL.
- [ ] Review every incremental reuse decision against `fact_origin`; downgrade to full fallback when ownership is incomplete.
- [ ] Request whole-branch code review and address findings one focused commit at a time.
- [ ] Merge the clean reviewed branch into `main`, rerun verification on `main`, then remove only the merged clean worktree.
