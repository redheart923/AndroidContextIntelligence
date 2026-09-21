CREATE TABLE source_snapshot (
  snapshot_id TEXT PRIMARY KEY,
  parent_snapshot_id TEXT REFERENCES source_snapshot(snapshot_id),
  build_id TEXT NOT NULL,
  analysis_scope TEXT NOT NULL CHECK(analysis_scope IN ('aosp', 'partial')),
  platform_identity TEXT,
  schema_fingerprint TEXT NOT NULL CHECK(length(schema_fingerprint) = 64),
  config_fingerprint TEXT NOT NULL CHECK(length(config_fingerprint) = 64),
  parser_fingerprint TEXT NOT NULL CHECK(length(parser_fingerprint) = 64),
  correction_fingerprint TEXT NOT NULL CHECK(length(correction_fingerprint) = 64),
  build_input_fingerprint TEXT NOT NULL CHECK(length(build_input_fingerprint) = 64),
  semantic_fingerprint TEXT NOT NULL CHECK(length(semantic_fingerprint) = 64),
  status TEXT NOT NULL CHECK(status IN (
    'planned', 'running', 'verified', 'published', 'failed'
  )),
  created_at TEXT NOT NULL,
  properties_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE source_file_state (
  snapshot_id TEXT NOT NULL REFERENCES source_snapshot(snapshot_id),
  repository TEXT NOT NULL CHECK(length(repository) > 0),
  relative_path TEXT NOT NULL CHECK(length(relative_path) > 0),
  workspace_path TEXT NOT NULL CHECK(length(workspace_path) > 0),
  language TEXT NOT NULL CHECK(length(language) > 0),
  content_hash TEXT NOT NULL CHECK(length(content_hash) = 64),
  size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
  source_revision TEXT,
  properties_json TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY(snapshot_id, repository, relative_path)
);

CREATE INDEX idx_source_file_state_scope
  ON source_file_state(repository, relative_path);

CREATE TABLE fact_origin (
  fact_uri TEXT NOT NULL,
  fact_kind TEXT NOT NULL CHECK(length(fact_kind) > 0),
  capability TEXT NOT NULL CHECK(length(capability) > 0),
  repository TEXT NOT NULL CHECK(length(repository) > 0),
  relative_path TEXT NOT NULL CHECK(length(relative_path) > 0),
  input_hash TEXT NOT NULL CHECK(length(input_hash) = 64),
  extractor TEXT NOT NULL CHECK(length(extractor) > 0),
  extractor_version TEXT NOT NULL CHECK(length(extractor_version) > 0),
  semantic_profile_version TEXT NOT NULL CHECK(length(semantic_profile_version) > 0),
  source_revision TEXT,
  evidence_kind TEXT NOT NULL CHECK(length(evidence_kind) > 0),
  details_json TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY(
    fact_uri, capability, repository, relative_path,
    extractor, extractor_version, semantic_profile_version
  )
);

CREATE INDEX idx_fact_origin_scope
  ON fact_origin(capability, repository, relative_path);
CREATE INDEX idx_fact_origin_uri ON fact_origin(fact_uri);

CREATE TABLE incremental_run (
  run_id TEXT PRIMARY KEY,
  parent_snapshot_id TEXT REFERENCES source_snapshot(snapshot_id),
  target_snapshot_id TEXT NOT NULL REFERENCES source_snapshot(snapshot_id),
  execution_mode TEXT NOT NULL CHECK(execution_mode IN (
    'incremental', 'full_fallback', 'force_full'
  )),
  plan_fingerprint TEXT NOT NULL CHECK(length(plan_fingerprint) = 64),
  status TEXT NOT NULL CHECK(status IN (
    'planned', 'running', 'failed', 'verified'
  )),
  started_at TEXT NOT NULL,
  completed_at TEXT,
  fallback_reason TEXT,
  counts_json TEXT NOT NULL DEFAULT '{}',
  timings_json TEXT NOT NULL DEFAULT '{}',
  failure_message TEXT,
  properties_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE incremental_task (
  run_id TEXT NOT NULL REFERENCES incremental_run(run_id) ON DELETE CASCADE,
  task_id TEXT NOT NULL,
  capability TEXT NOT NULL CHECK(length(capability) > 0),
  repository TEXT,
  relative_path TEXT,
  scope TEXT NOT NULL CHECK(scope IN ('file', 'repository', 'global')),
  status TEXT NOT NULL CHECK(status IN (
    'planned', 'running', 'reused', 'recomputed', 'deleted', 'failed', 'verified'
  )),
  reason_code TEXT NOT NULL,
  started_at TEXT,
  completed_at TEXT,
  counts_json TEXT NOT NULL DEFAULT '{}',
  failure_message TEXT,
  properties_json TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY(run_id, task_id)
);

CREATE INDEX idx_incremental_task_scope
  ON incremental_task(capability, repository, relative_path);
