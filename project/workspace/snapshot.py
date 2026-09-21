from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Mapping

from .models import WorkspacePlan
from .platform_identity import detect_platform_identity
from .revisions import canonical_source_inventory


SNAPSHOT_SCHEMA_VERSION = 1


class SnapshotError(ValueError):
    pass


@dataclass(frozen=True)
class SnapshotRepository:
    name: str
    revision: str | None
    revision_state: str
    dirty: bool | None
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    languages: tuple[str, ...]
    inventory_hash: str


@dataclass(frozen=True)
class InputIdentity:
    kind: str
    name: str
    content_hash: str
    properties: Mapping[str, object]


@dataclass(frozen=True)
class FileState:
    repository: str
    relative_path: str
    workspace_path: str
    language: str
    size_bytes: int
    content_hash: str
    source_revision: str | None


@dataclass(frozen=True)
class SourceSnapshot:
    schema_version: int
    snapshot_id: str
    analysis_scope: str
    full_aosp_coverage: bool
    platform_identity: str
    repositories: tuple[SnapshotRepository, ...]
    files: tuple[FileState, ...]
    input_identities: tuple[InputIdentity, ...]


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def snapshot_fingerprint(payload: Mapping[str, object]) -> str:
    normalized = {
        key: value
        for key, value in payload.items()
        if key not in {"snapshot_id", "created_at"}
    }
    return hashlib.sha256(_canonical_json(normalized)).hexdigest()


def _read_stable_file(path: Path) -> tuple[bytes, os.stat_result]:
    before = path.stat()
    content = path.read_bytes()
    after = path.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (
        after.st_size,
        after.st_mtime_ns,
        after.st_ino,
    ):
        raise SnapshotError(f"source changed while hashing: {path}")
    return content, after


def _normalize_relative(value: str) -> str:
    path = PurePosixPath(value.replace("\\", "/"))
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise SnapshotError(f"invalid logical path: {value}")
    return path.as_posix()


def _aggregate_hash(items: tuple[tuple[str, str], ...]) -> str:
    return hashlib.sha256(_canonical_json(items)).hexdigest()


def _file_identity(kind: str, name: str, path: Path) -> InputIdentity:
    content, _ = _read_stable_file(path)
    return InputIdentity(
        kind=kind,
        name=_normalize_relative(name),
        content_hash=hashlib.sha256(content).hexdigest(),
        properties={"size_bytes": len(content)},
    )


def _directory_identities(
    kind: str,
    directory: Path,
) -> tuple[InputIdentity, ...]:
    if not directory.exists():
        return ()
    if not directory.is_dir():
        raise SnapshotError(f"expected directory for {kind}: {directory}")
    return tuple(
        _file_identity(kind, path.relative_to(directory).as_posix(), path)
        for path in sorted(
            (item for item in directory.rglob("*") if item.is_file()),
            key=lambda item: item.relative_to(directory).as_posix(),
        )
    )


def _input_identities(
    *,
    source_config: Path,
    local_config: Path | None,
    parser_registry: Path,
    corrections_dir: Path,
    migrations_dir: Path,
    build_inputs: Path | None,
) -> tuple[InputIdentity, ...]:
    identities = [
        _file_identity("config", "source_roots.default.toml", source_config),
        _file_identity("parser_profile", "parser_registry.toml", parser_registry),
    ]
    if local_config is not None and local_config.is_file():
        identities.append(
            _file_identity("config", "source_roots.local.toml", local_config)
        )
    identities.extend(_directory_identities("correction", corrections_dir))
    identities.extend(_directory_identities("migration", migrations_dir))
    if build_inputs is not None and build_inputs.exists():
        if build_inputs.is_dir():
            identities.extend(_directory_identities("build_input", build_inputs))
        else:
            identities.append(
                _file_identity("build_input", build_inputs.name, build_inputs)
            )
    return tuple(sorted(identities, key=lambda item: (item.kind, item.name)))


def _workspace_prefix(repository_name: str, repository_path: str) -> str:
    path = PurePosixPath(repository_path.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        return _normalize_relative(repository_name)
    return _normalize_relative(repository_path)


def collect_source_snapshot(
    plan: WorkspacePlan,
    *,
    source_config: Path,
    local_config: Path | None,
    parser_registry: Path,
    corrections_dir: Path,
    migrations_dir: Path,
    build_inputs: Path | None,
) -> SourceSnapshot:
    aosp_root = Path(plan.aosp_root)
    platform = detect_platform_identity(aosp_root, None)
    files: list[FileState] = []
    repositories: list[SnapshotRepository] = []
    seen_files: set[tuple[str, str]] = set()

    for repository in sorted(
        (item for item in plan.repositories if item.enabled),
        key=lambda item: item.name,
    ):
        physical = Path(repository.path)
        if not physical.is_absolute():
            physical = aosp_root / physical
        inventory = canonical_source_inventory(
            physical,
            repository.include,
            tuple(sorted(set(plan.default_exclude + repository.exclude))),
            repository.languages,
            read_file=lambda path: _read_stable_file(path)[0],
        )
        inventory_pairs = tuple(
            (item.relative_path, item.content_hash) for item in inventory
        )
        repositories.append(
            SnapshotRepository(
                name=repository.name,
                revision=repository.revision,
                revision_state=repository.revision_state,
                dirty=repository.revision_dirty,
                include=tuple(sorted(repository.include)),
                exclude=tuple(sorted(set(plan.default_exclude + repository.exclude))),
                languages=tuple(sorted(repository.languages)),
                inventory_hash=_aggregate_hash(inventory_pairs),
            )
        )
        prefix = _workspace_prefix(repository.name, repository.path)
        for item in inventory:
            relative_path = _normalize_relative(item.relative_path)
            identity = (repository.name, relative_path)
            if identity in seen_files:
                raise SnapshotError(
                    "duplicate source identity: "
                    f"{repository.name}:{relative_path}"
                )
            seen_files.add(identity)
            files.append(
                FileState(
                    repository=repository.name,
                    relative_path=relative_path,
                    workspace_path=(
                        PurePosixPath(prefix) / PurePosixPath(relative_path)
                    ).as_posix(),
                    language=item.language,
                    size_bytes=item.size_bytes,
                    content_hash=item.content_hash,
                    source_revision=repository.revision,
                )
            )

    input_identities = list(
        _input_identities(
            source_config=source_config,
            local_config=local_config,
            parser_registry=parser_registry,
            corrections_dir=corrections_dir,
            migrations_dir=migrations_dir,
            build_inputs=build_inputs,
        )
    )
    input_identities.append(
        InputIdentity(
            kind="platform",
            name="android-platform",
            content_hash=platform.fingerprint,
            properties=platform.to_dict(),
        )
    )
    ordered_files = tuple(
        sorted(files, key=lambda item: (item.repository, item.relative_path))
    )
    ordered_repositories = tuple(repositories)
    ordered_inputs = tuple(
        sorted(input_identities, key=lambda item: (item.kind, item.name))
    )
    payload: dict[str, object] = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "analysis_scope": plan.analysis_scope,
        "full_aosp_coverage": plan.full_aosp_coverage,
        "platform_identity": platform.fingerprint,
        "repositories": [asdict(item) for item in ordered_repositories],
        "files": [asdict(item) for item in ordered_files],
        "input_identities": [asdict(item) for item in ordered_inputs],
    }
    return SourceSnapshot(
        schema_version=SNAPSHOT_SCHEMA_VERSION,
        snapshot_id=snapshot_fingerprint(payload),
        analysis_scope=plan.analysis_scope,
        full_aosp_coverage=plan.full_aosp_coverage,
        platform_identity=platform.fingerprint,
        repositories=ordered_repositories,
        files=ordered_files,
        input_identities=ordered_inputs,
    )


def _snapshot_dict(snapshot: SourceSnapshot) -> dict[str, object]:
    return asdict(snapshot)


def write_snapshot(path: Path, snapshot: SourceSnapshot) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(_canonical_json(_snapshot_dict(snapshot)) + b"\n")
    temporary.replace(path)


def load_snapshot(path: Path) -> SourceSnapshot:
    payload = json.loads(path.read_text(encoding="utf-8"))
    snapshot = SourceSnapshot(
        schema_version=int(payload["schema_version"]),
        snapshot_id=str(payload["snapshot_id"]),
        analysis_scope=str(payload["analysis_scope"]),
        full_aosp_coverage=bool(payload["full_aosp_coverage"]),
        platform_identity=str(payload["platform_identity"]),
        repositories=tuple(
            SnapshotRepository(
                name=str(item["name"]),
                revision=item.get("revision"),
                revision_state=str(item["revision_state"]),
                dirty=item.get("dirty"),
                include=tuple(item.get("include", ())),
                exclude=tuple(item.get("exclude", ())),
                languages=tuple(item.get("languages", ())),
                inventory_hash=str(item["inventory_hash"]),
            )
            for item in payload.get("repositories", ())
        ),
        files=tuple(
            FileState(
                repository=str(item["repository"]),
                relative_path=_normalize_relative(str(item["relative_path"])),
                workspace_path=_normalize_relative(str(item["workspace_path"])),
                language=str(item["language"]),
                size_bytes=int(item["size_bytes"]),
                content_hash=str(item["content_hash"]),
                source_revision=item.get("source_revision"),
            )
            for item in payload.get("files", ())
        ),
        input_identities=tuple(
            InputIdentity(
                kind=str(item["kind"]),
                name=_normalize_relative(str(item["name"])),
                content_hash=str(item["content_hash"]),
                properties=dict(item.get("properties", {})),
            )
            for item in payload.get("input_identities", ())
        ),
    )
    expected = snapshot_fingerprint(_snapshot_dict(snapshot))
    if snapshot.snapshot_id != expected:
        raise SnapshotError("snapshot fingerprint mismatch")
    identities = [(item.repository, item.relative_path) for item in snapshot.files]
    if len(identities) != len(set(identities)):
        raise SnapshotError("duplicate source identity in snapshot")
    return snapshot
