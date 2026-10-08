from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from workspace.incremental_planner import build_incremental_plan
from workspace.incremental_validation import (
    OriginCapabilityCoverage,
    OriginCoverageReport,
)
from workspace.registry import load_parser_registry
from workspace.snapshot import FileState, InputIdentity, SourceSnapshot


ROOT = Path(__file__).resolve().parents[2]


def file(path: str, digest: str, *, repository: str = "frameworks/base") -> FileState:
    suffix = Path(path).suffix
    language = {
        ".java": "java",
        ".kt": "kotlin",
        ".aidl": "aidl",
        ".xml": "xml",
        ".c": "c",
        ".cpp": "cpp",
        ".rs": "rust",
        ".bp": "blueprint",
    }.get(suffix, "blueprint" if path == "Android.bp" else "unknown")
    return FileState(
        repository=repository,
        relative_path=path,
        workspace_path=f"{repository}/{path}",
        language=language,
        size_bytes=1,
        content_hash=digest,
        source_revision="rev",
    )


def identity(kind: str, name: str, value: str) -> InputIdentity:
    return InputIdentity(kind, name, value, {})


def snapshot(
    *,
    files: tuple[FileState, ...] = (),
    schema_version: int = 1,
    scope: str = "aosp",
    inputs: tuple[InputIdentity, ...] = (),
    snapshot_id: str = "snapshot",
) -> SourceSnapshot:
    return SourceSnapshot(
        schema_version=schema_version,
        snapshot_id=snapshot_id,
        analysis_scope=scope,
        full_aosp_coverage=True,
        platform_identity="platform",
        repositories=(),
        files=files,
        input_identities=inputs,
    )


def registry():
    return load_parser_registry(ROOT / "config/parser_registry.toml")


def coverage(*, missing: set[str] | None = None) -> OriginCoverageReport:
    missing = missing or set()
    capabilities = {
        name: OriginCapabilityCoverage(
            name,
            "incomplete" if name in missing else "complete",
            0 if name in missing else 1,
            1 if name in missing else 0,
        )
        for name in registry().incremental_capabilities
    }
    return OriginCoverageReport(capabilities)


def plan(before: SourceSnapshot, after: SourceSnapshot, *, missing: set[str] | None = None):
    return build_incremental_plan(before, after, registry(), coverage(missing=missing))


def scheduled(value) -> set[str]:
    return {
        task.capability
        for task in value.tasks
        if task.action in {"recompute", "delete"}
    }


def test_path_move_is_delete_plus_add() -> None:
    before = snapshot(files=(file("src/Old.java", "a" * 64),), snapshot_id="before")
    after = snapshot(files=(file("src/New.java", "a" * 64),), snapshot_id="after")

    value = plan(before, after)

    assert [(delta.change, (delta.after or delta.before).relative_path) for delta in value.deltas] == [
        ("added", "src/New.java"),
        ("deleted", "src/Old.java"),
    ]


def test_mtime_is_not_part_of_delta() -> None:
    before = snapshot(files=(file("A.java", "a" * 64),), snapshot_id="before")
    after = snapshot(files=(file("A.java", "a" * 64),), snapshot_id="after")

    assert plan(before, after).changed_file_count == 0


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            "core/A.java",
            {
                "java_symbols",
                "java_inheritance",
                "aidl_binder",
                "service_registration",
                "permission_semantics",
                "call_graph",
                "jni_bindings",
            },
        ),
        ("core/IThing.aidl", {"aidl_binder"}),
        ("permissions/platform.xml", {"permission_semantics"}),
        ("native/A.cpp", {"native_symbols", "jni_bindings"}),
        (
            "Android.bp",
            {"soong_build_graph", "native_symbols", "jni_bindings"},
        ),
    ],
)
def test_change_routes_to_declared_capabilities(path: str, expected: set[str]) -> None:
    before = snapshot(files=(file(path, "a" * 64),), snapshot_id="before")
    after = snapshot(files=(file(path, "b" * 64),), snapshot_id="after")

    assert scheduled(plan(before, after)) == expected


def test_parser_version_only_invalidates_declared_capability() -> None:
    before = snapshot(
        inputs=(identity("semantic_profile", "native_symbols", "a" * 64),),
        snapshot_id="before",
    )
    after = snapshot(
        inputs=(identity("semantic_profile", "native_symbols", "b" * 64),),
        snapshot_id="after",
    )

    value = plan(before, after)

    native = next(task for task in value.tasks if task.capability == "native_symbols")
    assert native.reason_codes == ("semantic_profile_changed",)


def test_missing_origin_coverage_for_changed_capability_forces_full_fallback() -> None:
    before = snapshot(files=(file("A.java", "a" * 64),), snapshot_id="before")
    after = snapshot(files=(file("A.java", "b" * 64),), snapshot_id="after")

    value = plan(before, after, missing={"java_symbols"})

    assert value.execution_mode == "full_fallback"
    fallback = next(task for task in value.tasks if task.scope_kind == "full_build")
    assert "origin_coverage_incomplete" in fallback.reason_codes


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (snapshot(schema_version=1, snapshot_id="before"), snapshot(schema_version=2, snapshot_id="after")),
        (
            snapshot(inputs=(identity("identity_codec", "fact_uri", "a" * 64),), snapshot_id="before"),
            snapshot(inputs=(identity("identity_codec", "fact_uri", "b" * 64),), snapshot_id="after"),
        ),
    ],
)
def test_schema_or_identity_codec_change_forces_full_fallback(
    before: SourceSnapshot,
    after: SourceSnapshot,
) -> None:
    assert plan(before, after).execution_mode == "full_fallback"


def test_plan_is_deterministic_for_input_order() -> None:
    files = (file("B.java", "b" * 64), file("A.java", "a" * 64))
    before = snapshot(files=files, snapshot_id="before")
    after = snapshot(
        files=tuple(replace(item, content_hash="c" * 64) for item in reversed(files)),
        snapshot_id="after",
    )

    first = plan(before, after)
    second = plan(
        replace(before, files=tuple(reversed(before.files))),
        replace(after, files=tuple(reversed(after.files))),
    )

    assert first == second
    assert first.fingerprint == second.fingerprint


def test_registry_rejects_unknown_incremental_language(tmp_path: Path) -> None:
    path = tmp_path / "registry.toml"
    path.write_text(
        '''
[parsers.java]
implementation = "java"
enabled = true
capabilities = ["symbols"]

[incremental.capabilities.java_symbols]
incremental_scope = "file"
source_languages = ["java", "unknown"]
dependency_capabilities = []
semantic_profile_version = "java/v1"
''',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="unknown source language"):
        load_parser_registry(path)


def test_registry_rejects_unknown_incremental_dependency(tmp_path: Path) -> None:
    path = tmp_path / "registry.toml"
    path.write_text(
        '''
[parsers.java]
implementation = "java"
enabled = true
capabilities = ["symbols"]

[incremental.capabilities.java_symbols]
incremental_scope = "file"
source_languages = ["java"]
dependency_capabilities = ["missing"]
semantic_profile_version = "java/v1"
''',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="unknown dependency capability"):
        load_parser_registry(path)


@pytest.mark.parametrize("kind", ["config", "parser_profile", "platform"])
def test_real_snapshot_global_inputs_cannot_silently_reuse(kind: str) -> None:
    before = snapshot(inputs=(identity(kind, "global", "a" * 64),), snapshot_id="before")
    after = snapshot(inputs=(identity(kind, "global", "b" * 64),), snapshot_id="after")

    value = plan(before, after)

    assert value.execution_mode == "full_fallback" or scheduled(value)


def test_unchanged_capability_without_ownership_cannot_be_reused() -> None:
    before = snapshot(files=(file("A.java", "a" * 64),), snapshot_id="before")
    after = replace(before, snapshot_id="after")

    assert plan(before, after, missing={"java_symbols"}).execution_mode == "full_fallback"


def test_deleting_one_file_recomputes_repository_capabilities() -> None:
    before = snapshot(files=(file("A.java", "a" * 64),), snapshot_id="before")
    after = snapshot(snapshot_id="after")

    value = plan(before, after)

    assert next(task for task in value.tasks if task.capability == "java_symbols").action == "delete"
    assert next(task for task in value.tasks if task.capability == "permission_semantics").action == "recompute"


def test_cross_language_linkers_use_global_recompute_scope() -> None:
    value = plan(
        snapshot(files=(file("A.java", "a" * 64),), snapshot_id="before"),
        snapshot(files=(file("A.java", "b" * 64),), snapshot_id="after"),
    )
    for capability in ("permission_semantics", "jni_bindings"):
        assert next(task for task in value.tasks if task.capability == capability).scope_kind == "capability"


def test_language_reclassification_invalidates_both_parsers() -> None:
    old = file("Source.h", "a" * 64)
    before = snapshot(files=(replace(old, language="java"),), snapshot_id="before")
    after = snapshot(files=(replace(old, language="kotlin"),), snapshot_id="after")

    assert {"java_symbols", "kotlin_symbols"} <= scheduled(plan(before, after))
