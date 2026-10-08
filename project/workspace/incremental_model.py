from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Literal

from .snapshot import FileState


ChangeKind = Literal["added", "modified", "deleted", "unchanged"]
ScopeKind = Literal["file", "repository", "capability", "full_build"]
TaskAction = Literal["reuse", "recompute", "delete", "full_fallback"]


@dataclass(frozen=True)
class FileDelta:
    change: ChangeKind
    before: FileState | None
    after: FileState | None


@dataclass(frozen=True)
class IncrementalTask:
    capability: str
    scope_kind: ScopeKind
    repositories: tuple[str, ...]
    paths: tuple[str, ...]
    action: TaskAction
    reason_codes: tuple[str, ...]


@dataclass(frozen=True)
class IncrementalPlan:
    schema_version: int
    parent_snapshot_id: str | None
    target_snapshot_id: str
    execution_mode: Literal["incremental", "full_fallback"]
    deltas: tuple[FileDelta, ...]
    tasks: tuple[IncrementalTask, ...]
    fingerprint: str

    @property
    def changed_file_count(self) -> int:
        return sum(delta.change != "unchanged" for delta in self.deltas)


def plan_fingerprint(payload: dict[str, object]) -> str:
    normalized = {
        key: value for key, value in payload.items() if key != "fingerprint"
    }
    raw = json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def plan_payload(plan: IncrementalPlan) -> dict[str, object]:
    return asdict(plan)
