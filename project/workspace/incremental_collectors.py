from __future__ import annotations

import json
import hashlib
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from collectors.source.ctags_importer import (
    KIND_MAP, OWNER_KIND_MAP, KOTLIN_KIND_MAP, KOTLIN_OWNER_KIND_MAP,
    first_pass, second_pass, normalize_path,
)
from .models import WorkspacePlan
from .snapshot import SourceSnapshot, FileState


@dataclass(frozen=True)
class CollectorRequest:
    capability: str
    scope_kind: str
    repositories: tuple[str, ...]
    paths: tuple[str, ...]


@dataclass(frozen=True)
class CollectorExecutionContext:
    database: Path
    workspace_plan: WorkspacePlan
    snapshot: SourceSnapshot
    raw_root: Path
    build_inputs: Path | None


@dataclass(frozen=True)
class CollectorResult:
    capabilities: tuple[str, ...]
    observed_paths: tuple[str, ...]
    active_fact_count: int
    candidate_count: int
    diagnostic_count: int
    status: Literal["complete", "degraded", "failed"]


GLOBAL_CAPABILITIES = {
    "aidl_binder", "permission_semantics", "jni_bindings",
    "soong_build_graph", "call_graph",
}


def normalize_request(request: CollectorRequest) -> CollectorRequest:
    if request.scope_kind not in {"file", "repository", "capability"}:
        raise ValueError(f"invalid collector scope: {request.scope_kind}")
    for path in request.paths:
        normalized = PurePosixPath(path.replace("\\", "/"))
        if normalized.is_absolute() or ".." in normalized.parts:
            raise ValueError(f"invalid collector path: {path}")
    if request.capability in GLOBAL_CAPABILITIES:
        return CollectorRequest(request.capability, "capability", (), ())
    return CollectorRequest(request.capability, request.scope_kind,
                            tuple(sorted(set(request.repositories))),
                            tuple(sorted(set(request.paths))))


def _physical_path(state: FileState, context: CollectorExecutionContext) -> Path:
    repository = next((item for item in context.workspace_plan.repositories
                       if item.name == state.repository and item.enabled), None)
    if repository is None:
        raise ValueError(f"source repository is unavailable: {state.repository}")
    root = Path(repository.path)
    if not root.is_absolute():
        root = Path(context.workspace_plan.aosp_root) / root
    result = root / state.relative_path
    result.resolve().relative_to(root.resolve())
    return result


def _selected_files(request: CollectorRequest, context: CollectorExecutionContext,
                    language: str) -> tuple[FileState, ...]:
    if request.scope_kind == "file" and (not request.repositories or not request.paths):
        raise ValueError("file collector requests require repositories and paths")
    return tuple(sorted((item for item in context.snapshot.files
                         if item.language == language
                         and (not request.repositories or item.repository in request.repositories)
                         and (request.scope_kind != "file" or item.relative_path in request.paths
                              or item.workspace_path in request.paths)),
                        key=lambda item: (item.repository, item.relative_path)))


def _run_symbols(request: CollectorRequest, context: CollectorExecutionContext) -> CollectorResult:
    language = "kotlin" if request.capability == "kotlin_symbols" else "java"
    files = _selected_files(request, context, language)
    context.raw_root.mkdir(parents=True, exist_ok=True)
    aosp_root = Path(context.workspace_plan.aosp_root)
    for repository in sorted({item.repository for item in files}):
        selected = tuple(item for item in files if item.repository == repository)
        physical = tuple(_physical_path(item, context) for item in selected)
        def verify_inputs() -> None:
            for state, source in zip(selected, physical):
                if hashlib.sha256(source.read_bytes()).hexdigest() != state.content_hash:
                    raise ValueError(f"source changed since snapshot: {state.workspace_path}")
        verify_inputs()
        # Pass exact files to Ctags: never broaden an incremental request to -R.
        output = context.raw_root / (repository.replace("/", "-") + f"-{language}.jsonl")
        subprocess.run([
            "ctags", f"--languages={'Kotlin' if language == 'kotlin' else 'Java'}",
            "--output-format=json", "--fields=+nKSEie", "-f", str(output),
            *(str(path) for path in physical),
        ], check=True)
        verify_inputs()
        inputs = {
            "schema_version": 1,
            "capability": request.capability,
            "semantic_profile_version": f"{language}-symbols/v1",
            "files": {
                normalize_path(str(path), aosp_root): {
                    "repository": item.repository,
                    "relative_path": item.relative_path,
                    "sha256": item.content_hash,
                }
                for item, path in zip(selected, physical)
            },
        }
        (output.with_suffix(".origins.json")).write_text(
            json.dumps(inputs, sort_keys=True), encoding="utf-8")
        kinds = KOTLIN_KIND_MAP if language == "kotlin" else KIND_MAP
        owners = KOTLIN_OWNER_KIND_MAP if language == "kotlin" else OWNER_KIND_MAP
        first_pass(output, context.database, aosp_root, kind_map=kinds,
                   repository=repository, source_revision=selected[0].source_revision or "unknown",
                   origin_input_map=inputs)
        second_pass(output, context.database, aosp_root, kind_map=kinds,
                    owner_kind_map=owners, source_revision=selected[0].source_revision or "unknown",
                    origin_input_map=inputs)
    with sqlite3.connect(context.database) as connection:
        count = connection.execute(
            "SELECT COUNT(DISTINCT fact_uri) FROM fact_origin WHERE capability=?",
            (request.capability,),
        ).fetchone()[0]
    return CollectorResult((request.capability,), tuple(item.workspace_path for item in files),
                           int(count), 0, 0, "complete")


def _run_aidl(request: CollectorRequest, context: CollectorExecutionContext) -> CollectorResult:
    from collectors.binder.aidl_binder_importer import (
        parse_aidl, build_simple_name_index, parse_java_binder_implementations,
        import_aidl_interfaces, import_binder_relations,
    )
    from .origin_inputs import SourceOriginWriter
    from .incremental_validation import OriginSelector, revoke_origins

    files = tuple(sorted(
        (*_selected_files(request, context, "aidl"), *_selected_files(request, context, "java")),
        key=lambda item: item.workspace_path,
    ))
    root = Path(context.workspace_plan.aosp_root)
    physical = {item.workspace_path: _physical_path(item, context) for item in files}

    def verify_inputs() -> None:
        for item in files:
            if hashlib.sha256(physical[item.workspace_path].read_bytes()).hexdigest() != item.content_hash:
                raise ValueError(f"source changed since snapshot: {item.workspace_path}")

    verify_inputs()
    interfaces = []
    diagnostics = []
    for item in files:
        if item.language != "aidl":
            continue
        try:
            interfaces.append(parse_aidl(physical[item.workspace_path]))
        except ValueError as error:
            # Unsupported declarations are still reported; never claim complete parsing.
            diagnostics.append({"path": item.workspace_path, "reason": str(error)})
    index = build_simple_name_index(interfaces)
    relations = [relation for item in files if item.language == "java"
                 for relation in parse_java_binder_implementations(physical[item.workspace_path], index)]
    verify_inputs()
    inputs = {"schema_version": 1, "capability": request.capability, "files": {
        normalize_path(str(physical[item.workspace_path]), root): {
            "repository": item.repository, "relative_path": item.relative_path,
            "sha256": item.content_hash,
        } for item in files
    }}
    writer = SourceOriginWriter(context.database, inputs)
    try:
        writer.c.execute("BEGIN")
        revoke_origins(writer.c, [OriginSelector(request.capability)])
        import_aidl_interfaces(writer, interfaces, root)
        origins: dict[str, tuple] = {}
        for interface in interfaces:
            source = normalize_path(str(interface.source_path), root)
            origins[interface.qualified_name] = (*origins.get(interface.qualified_name, ()), writer.origins[source])
        inserted, unresolved = import_binder_relations(writer, context.database, relations, root, origins)
        verify_inputs()
        count = writer.c.execute("SELECT COUNT(DISTINCT fact_uri) FROM fact_origin WHERE capability=?",
                                 (request.capability,)).fetchone()[0]
    except BaseException:
        writer.c.rollback()
        raise
    finally:
        writer.close()
    context.raw_root.mkdir(parents=True, exist_ok=True)
    (context.raw_root / "aidl-binder-report.json").write_text(json.dumps({
        "interfaces": len(interfaces), "binder_relations": inserted,
        "unresolved": unresolved, "diagnostics": diagnostics,
    }, sort_keys=True), encoding="utf-8")
    return CollectorResult((request.capability,), tuple(item.workspace_path for item in files),
                           count, len(relations), unresolved + len(diagnostics),
                           "degraded" if unresolved or diagnostics else "complete")


COLLECTORS = {"java_symbols": _run_symbols, "kotlin_symbols": _run_symbols,
              "aidl_binder": _run_aidl}


def run_collector_request(request: CollectorRequest,
                          context: CollectorExecutionContext) -> CollectorResult:
    request = normalize_request(request)
    adapter = COLLECTORS.get(request.capability)
    if adapter is None:
        raise ValueError(f"collector adapter unavailable: {request.capability}")
    return adapter(request, context)
