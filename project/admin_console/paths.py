"""Resolve explicitly registered directories under operator-approved roots."""
from pathlib import Path

INPUT_KINDS = frozenset({"source_root", "vendor_artifacts", "decompiled_source", "codeql_database"})


class PathPolicy:
    def __init__(self, allowed_roots: tuple[Path, ...]):
        if not allowed_roots:
            raise ValueError("at least one allowed root is required")
        try:
            self.roots = tuple(p.resolve(strict=True) for p in allowed_roots)
        except (OSError, RuntimeError) as exc:
            raise ValueError("allowed roots must exist") from exc
        if any(not p.is_dir() for p in self.roots):
            raise ValueError("allowed roots must be directories")

    def resolve(self, path: str, *, kind: str) -> Path:
        if kind not in INPUT_KINDS | {"install_root"}:
            raise ValueError("unsupported input kind")
        if not isinstance(path, str) or "\0" in path or "://" in path or not Path(path).is_absolute():
            raise ValueError("provide an absolute local directory")
        try:
            resolved = Path(path).resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError("directory does not exist") from exc
        if not resolved.is_dir() or not any(resolved.is_relative_to(root) for root in self.roots):
            raise ValueError("directory is outside allowed roots")
        return resolved
