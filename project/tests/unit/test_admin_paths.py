from pathlib import Path

import pytest

from admin_console.paths import PathPolicy


def test_paths_require_existing_absolute_allowed_directory(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    source = allowed / "source"
    source.mkdir()
    policy = PathPolicy((allowed,))
    assert policy.resolve(str(source), kind="source_root") == source
    for invalid in ("relative", "https://example.com/source", "a\0b", str(tmp_path), str(allowed / "missing")):
        with pytest.raises(ValueError):
            policy.resolve(invalid, kind="source_root")
    with pytest.raises(ValueError):
        policy.resolve(str(source), kind="executable")


def test_symlink_escape_rechecked_at_use(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    target = allowed / "target"
    target.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = allowed / "link"
    link.symlink_to(target, target_is_directory=True)
    policy = PathPolicy((allowed,))
    assert policy.resolve(str(link), kind="source_root") == target
    link.unlink()
    link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        policy.resolve(str(link), kind="source_root")


def test_policy_does_not_accept_empty_or_nonexistent_roots(tmp_path):
    with pytest.raises(ValueError):
        PathPolicy(())
    with pytest.raises(ValueError):
        PathPolicy((tmp_path / "missing",))


def test_registered_tree_rejects_escaping_artifact_symlink(tmp_path):
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    outside = tmp_path / "outside.apk"
    outside.write_bytes(b"not a real apk")
    (vendor / "input.apk").symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        PathPolicy((tmp_path,)).validate_tree(vendor)
