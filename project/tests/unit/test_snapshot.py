from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from workspace.models import RepositorySpec, WorkspacePlan
from workspace.snapshot import (
    SnapshotError,
    collect_source_snapshot,
    load_snapshot,
    write_snapshot,
)


@dataclass(frozen=True)
class SnapshotFixture:
    plan: WorkspacePlan
    source_config: Path
    local_config: Path | None
    parser_registry: Path
    corrections_dir: Path
    migrations_dir: Path
    build_inputs: Path | None


def fixture_workspace(
    root: Path,
    *,
    create_order: tuple[str, ...] = ("A.java",),
    files: dict[str, bytes] | None = None,
) -> SnapshotFixture:
    aosp_root = root / "aosp"
    repository = aosp_root / "frameworks/base"
    repository.mkdir(parents=True)
    payloads = files or {
        name: f"class {Path(name).stem} {{}}\n".encode("utf-8")
        for name in create_order
    }
    for name in create_order:
        path = repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payloads[name])
    for name, content in payloads.items():
        path = repository / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    source_config = root / "config/source_roots.toml"
    source_config.parent.mkdir(parents=True)
    source_config.write_text("[workspace]\nanalysis_scope='partial'\n", encoding="utf-8")
    parser_registry = root / "config/parser_registry.toml"
    parser_registry.write_text("[parsers.java]\nenabled=true\n", encoding="utf-8")
    corrections_dir = root / "corrections"
    corrections_dir.mkdir()
    (corrections_dir / "base.json").write_text('{"rules":[]}\n', encoding="utf-8")
    migrations_dir = root / "graph/migrations"
    migrations_dir.mkdir(parents=True)
    (migrations_dir / "001.sql").write_text("SELECT 1;\n", encoding="utf-8")

    plan = WorkspacePlan(
        aosp_root=str(aosp_root),
        analysis_scope="partial",
        full_aosp_coverage=False,
        default_exclude=(),
        repositories=(
            RepositorySpec(
                name="frameworks/base",
                path="frameworks/base",
                enabled=True,
                languages=("java",),
                revision_state="non_git",
            ),
        ),
        inventories=(),
        tasks=(),
    )
    return SnapshotFixture(
        plan=plan,
        source_config=source_config,
        local_config=None,
        parser_registry=parser_registry,
        corrections_dir=corrections_dir,
        migrations_dir=migrations_dir,
        build_inputs=None,
    )


def collect(fixture: SnapshotFixture):
    return collect_source_snapshot(
        fixture.plan,
        source_config=fixture.source_config,
        local_config=fixture.local_config,
        parser_registry=fixture.parser_registry,
        corrections_dir=fixture.corrections_dir,
        migrations_dir=fixture.migrations_dir,
        build_inputs=fixture.build_inputs,
    )


def test_snapshot_id_ignores_absolute_root_and_file_order(tmp_path: Path) -> None:
    left = fixture_workspace(
        tmp_path / "left",
        create_order=("B.java", "A.java"),
    )
    right = fixture_workspace(
        tmp_path / "right",
        create_order=("A.java", "B.java"),
    )

    assert collect(left).snapshot_id == collect(right).snapshot_id


def test_unicode_percent_and_space_paths_round_trip(tmp_path: Path) -> None:
    snapshot = collect(
        fixture_workspace(
            tmp_path,
            create_order=("src/权限 100%.java",),
            files={"src/权限 100%.java": b"class X {}\n"},
        )
    )
    output = tmp_path / "source-snapshot.json"

    write_snapshot(output, snapshot)

    assert load_snapshot(output) == snapshot
    assert snapshot.files[0].relative_path == "src/权限 100%.java"


def test_parser_and_correction_hashes_change_snapshot_id(tmp_path: Path) -> None:
    workspace = fixture_workspace(tmp_path)
    first = collect(workspace)

    workspace.parser_registry.write_text(
        "[parsers.java]\nenabled=false\n",
        encoding="utf-8",
    )
    second = collect(workspace)
    (workspace.corrections_dir / "base.json").write_text(
        '{"rules":[{"id":"fix"}]}\n',
        encoding="utf-8",
    )
    third = collect(workspace)

    assert first.snapshot_id != second.snapshot_id
    assert second.snapshot_id != third.snapshot_id


def test_source_mutation_during_hashing_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = fixture_workspace(tmp_path)
    target = Path(workspace.plan.aosp_root) / "frameworks/base/A.java"
    original_read_bytes = Path.read_bytes
    mutated = False

    def read_then_mutate(path: Path) -> bytes:
        nonlocal mutated
        content = original_read_bytes(path)
        if path == target and not mutated:
            mutated = True
            path.write_bytes(content + b"// changed\n")
        return content

    monkeypatch.setattr(Path, "read_bytes", read_then_mutate)

    with pytest.raises(SnapshotError, match="source changed while hashing"):
        collect(workspace)
