from __future__ import annotations

from dataclasses import asdict
from typing import Iterable

from .incremental_model import (
    FileDelta,
    IncrementalPlan,
    IncrementalTask,
    plan_fingerprint,
)
from .incremental_validation import OriginCoverageReport
from .registry import ParserRegistry
from .snapshot import FileState, InputIdentity, SourceSnapshot


PLAN_SCHEMA_VERSION = 1
REASON_CODES = frozenset(
    {
        "first_snapshot",
        "source_added",
        "source_modified",
        "source_deleted",
        "repository_set_changed",
        "scope_changed",
        "parser_changed",
        "semantic_profile_changed",
        "schema_changed",
        "identity_codec_changed",
        "correction_changed",
        "build_input_changed",
        "dependency_invalidated",
        "origin_coverage_incomplete",
        "no_change",
    }
)


def _file_key(value: FileState) -> tuple[str, str]:
    return value.repository, value.relative_path


def _deltas(
    previous: SourceSnapshot,
    current: SourceSnapshot,
) -> tuple[FileDelta, ...]:
    before = {_file_key(item): item for item in previous.files}
    after = {_file_key(item): item for item in current.files}
    result: list[FileDelta] = []
    for key in sorted(set(before) | set(after)):
        old = before.get(key)
        new = after.get(key)
        if old is None:
            result.append(FileDelta("added", None, new))
        elif new is None:
            result.append(FileDelta("deleted", old, None))
        elif (
            old.content_hash != new.content_hash
            or old.language != new.language
            or old.workspace_path != new.workspace_path
        ):
            result.append(FileDelta("modified", old, new))
    return tuple(result)


def _identity_map(
    values: Iterable[InputIdentity],
) -> dict[tuple[str, str], InputIdentity]:
    return {(item.kind, item.name): item for item in values}


def _changed_identities(
    previous: SourceSnapshot,
    current: SourceSnapshot,
) -> tuple[tuple[str, str], ...]:
    before = _identity_map(previous.input_identities)
    after = _identity_map(current.input_identities)
    return tuple(
        key
        for key in sorted(set(before) | set(after))
        if before.get(key) != after.get(key)
    )


def _fallback(
    previous: SourceSnapshot | None,
    current: SourceSnapshot,
    deltas: tuple[FileDelta, ...],
    reasons: Iterable[str],
) -> IncrementalPlan:
    codes = tuple(sorted(set(reasons)))
    task = IncrementalTask(
        capability="full_build",
        scope_kind="full_build",
        repositories=(),
        paths=(),
        action="full_fallback",
        reason_codes=codes,
    )
    payload: dict[str, object] = {
        "schema_version": PLAN_SCHEMA_VERSION,
        "parent_snapshot_id": previous.snapshot_id if previous else None,
        "target_snapshot_id": current.snapshot_id,
        "execution_mode": "full_fallback",
        "deltas": [asdict(item) for item in deltas],
        "tasks": [asdict(task)],
    }
    return IncrementalPlan(
        PLAN_SCHEMA_VERSION,
        previous.snapshot_id if previous else None,
        current.snapshot_id,
        "full_fallback",
        deltas,
        (task,),
        plan_fingerprint(payload),
    )


def _reason_for_delta(delta: FileDelta) -> str:
    return {
        "added": "source_added",
        "modified": "source_modified",
        "deleted": "source_deleted",
        "unchanged": "no_change",
    }[delta.change]


def _task_sort_key(task: IncrementalTask) -> tuple[object, ...]:
    return (
        task.capability,
        task.scope_kind,
        task.repositories,
        task.paths,
        task.action,
    )


def build_incremental_plan(
    previous: SourceSnapshot | None,
    current: SourceSnapshot,
    registry: ParserRegistry,
    coverage: OriginCoverageReport,
) -> IncrementalPlan:
    if previous is None:
        return _fallback(None, current, (), ("first_snapshot",))
    deltas = _deltas(previous, current)
    fallback_reasons: set[str] = set()
    if previous.schema_version != current.schema_version:
        fallback_reasons.add("schema_changed")
    if (
        previous.analysis_scope != current.analysis_scope
        or previous.full_aosp_coverage != current.full_aosp_coverage
    ):
        fallback_reasons.add("scope_changed")
    before_repositories = {item.name for item in previous.repositories}
    after_repositories = {item.name for item in current.repositories}
    repository_set_changed = before_repositories != after_repositories
    changed_inputs = _changed_identities(previous, current)
    if any(kind == "identity_codec" for kind, _ in changed_inputs):
        fallback_reasons.add("identity_codec_changed")
    if any(kind == "migration" for kind, _ in changed_inputs):
        fallback_reasons.add("schema_changed")
    if any(kind in {"config", "platform"} for kind, _ in changed_inputs):
        fallback_reasons.add("scope_changed")
    if previous.platform_identity != current.platform_identity:
        fallback_reasons.add("scope_changed")
    if fallback_reasons:
        return _fallback(previous, current, deltas, fallback_reasons)

    reasons: dict[str, set[str]] = {}
    repositories: dict[str, set[str]] = {}
    paths: dict[str, set[str]] = {}
    deletion_only: dict[str, bool] = {}
    specs = registry.incremental_capabilities
    for delta in deltas:
        state = delta.after or delta.before
        assert state is not None
        languages = {
            item.language for item in (delta.before, delta.after) if item is not None
        }
        for capability, spec in specs.items():
            if not languages.intersection(spec.source_languages):
                continue
            reasons.setdefault(capability, set()).add(_reason_for_delta(delta))
            repositories.setdefault(capability, set()).add(state.repository)
            paths.setdefault(capability, set()).add(state.relative_path)
            deletion_only[capability] = (
                deletion_only.get(capability, True) and delta.change == "deleted"
            )

    for kind, name in changed_inputs:
        if kind in {"semantic_profile", "parser_capability"} and name in specs:
            reasons.setdefault(name, set()).add(
                "semantic_profile_changed"
                if kind == "semantic_profile"
                else "parser_changed"
            )
            deletion_only[name] = False
        elif kind == "parser_profile":
            for capability in specs:
                reasons.setdefault(capability, set()).add("parser_changed")
                deletion_only[capability] = False
        elif kind == "correction":
            for capability in specs:
                reasons.setdefault(capability, set()).add("correction_changed")
                deletion_only[capability] = False
        elif kind == "build_input":
            for capability in ("soong_build_graph", "native_symbols", "jni_bindings"):
                if capability in specs:
                    reasons.setdefault(capability, set()).add("build_input_changed")
                    deletion_only[capability] = False

    if repository_set_changed:
        for capability in specs:
            reasons.setdefault(capability, set()).add("repository_set_changed")
            deletion_only[capability] = False

    changed = True
    while changed:
        changed = False
        invalidated = set(reasons)
        for capability, spec in specs.items():
            if capability in invalidated:
                continue
            if invalidated.intersection(spec.dependency_capabilities):
                reasons.setdefault(capability, set()).add(
                    "dependency_invalidated"
                )
                deletion_only[capability] = False
                changed = True

    incomplete = sorted(
        capability
        for capability in specs
        if (
            capability not in coverage.capabilities
            or coverage.capabilities[capability].status != "complete"
        )
    )
    if incomplete:
        return _fallback(
            previous,
            current,
            deltas,
            ("origin_coverage_incomplete",),
        )

    tasks: list[IncrementalTask] = []
    for capability, spec in specs.items():
        capability_reasons = reasons.get(capability)
        if capability_reasons is None:
            tasks.append(
                IncrementalTask(
                    capability,
                    spec.incremental_scope,
                    (),
                    (),
                    "reuse",
                    ("no_change",),
                )
            )
            continue
        task_paths = (
            tuple(sorted(paths.get(capability, set())))
            if spec.incremental_scope == "file"
            else ()
        )
        tasks.append(
            IncrementalTask(
                capability,
                spec.incremental_scope,
                tuple(sorted(repositories.get(capability, set()))),
                task_paths,
                "delete"
                if spec.incremental_scope == "file" and deletion_only.get(capability, False)
                else "recompute",
                tuple(sorted(capability_reasons)),
            )
        )
    ordered = tuple(sorted(tasks, key=_task_sort_key))
    payload = {
        "schema_version": PLAN_SCHEMA_VERSION,
        "parent_snapshot_id": previous.snapshot_id,
        "target_snapshot_id": current.snapshot_id,
        "execution_mode": "incremental",
        "deltas": [asdict(item) for item in deltas],
        "tasks": [asdict(item) for item in ordered],
    }
    return IncrementalPlan(
        PLAN_SCHEMA_VERSION,
        previous.snapshot_id,
        current.snapshot_id,
        "incremental",
        deltas,
        ordered,
        plan_fingerprint(payload),
    )
