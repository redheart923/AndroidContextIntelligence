"""Resolve explicitly registered directories under operator-approved roots."""
from pathlib import Path
import os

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

    def validate_tree(self, root: Path) -> None:
        """Reject static escaping symlinks, including artifact file symlinks.

        This is a preflight barrier, not OS-level isolation against a hostile
        local process changing files during a third-party parser invocation.
        """
        root = root.resolve(strict=True)
        for directory, dirs, files in os.walk(root, followlinks=False, onerror=lambda exc: (_ for _ in ()).throw(exc)):
            dirs[:] = [name for name in dirs if name not in {".git", ".repo", "out", "node_modules", "__pycache__"}]
            for name in dirs + files:
                path = Path(directory) / name
                if path.is_symlink():
                    try:
                        target = path.resolve(strict=True)
                    except (OSError, RuntimeError) as exc:
                        raise ValueError(f"invalid input symlink: {path}") from exc
                    if not target.is_relative_to(root):
                        raise ValueError(f"input symlink escapes registered directory: {path}")
