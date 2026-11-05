from __future__ import annotations

from pathlib import Path

import pytest

from infra.release.config import load_config
from infra.release.errors import ReleaseError
from infra.release.github import github_repo
from infra.release.runner import collect_assets, stage_and_commit


def write_config(root: Path) -> Path:
    (root / "VERSION").write_text("1.2.3\n", encoding="utf-8")
    path = root / ".infra-release.toml"
    path.write_text(
        """
[release]
tag_prefix = "v"
version_file = "VERSION"
test_commands = ["python -m pytest -q"]
build_commands = ["python -m build"]
assets = ["dist/*.whl", "dist/*.tgz"]

[git]
commit = true
push = false
tag = false
remote = "origin"
paths = ["README.md"]

[github]
release = false
draft = true
generate_notes = false
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return path


def test_load_config_and_resolve_tag(tmp_path: Path) -> None:
    write_config(tmp_path)
    config = load_config(tmp_path / ".infra-release.toml")

    assert config.root == tmp_path
    assert config.resolve_tag() == "v1.2.3"
    assert config.resolve_tag("v1.2.3") == "v1.2.3"
    assert config.git.paths == ("README.md",)
    assert config.github.draft is True
    assert config.github.generate_notes is False


def test_tag_must_match_version_file(tmp_path: Path) -> None:
    write_config(tmp_path)
    config = load_config(tmp_path / ".infra-release.toml")

    with pytest.raises(ReleaseError, match="does not match"):
        config.resolve_tag("v1.2.4")


def test_collect_assets_is_deduplicated_and_sorted(tmp_path: Path) -> None:
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "b.tgz").write_bytes(b"b")
    (tmp_path / "dist" / "a.whl").write_bytes(b"a")
    (tmp_path / "dist" / "ignore.txt").write_bytes(b"x")

    assets = collect_assets(tmp_path, ("dist/*.whl", "dist/*.tgz", "dist/*.tgz"))

    assert [path.name for path in assets] == ["a.whl", "b.tgz"]


@pytest.mark.parametrize(
    ("remote", "expected"),
    [
        ("git@github.com:owner/repo.git", "owner/repo"),
        ("ssh://git@github.com/owner/repo.git", "owner/repo"),
        ("https://github.com/owner/repo", "owner/repo"),
        ("https://github.com/owner/repo/", "owner/repo"),
    ],
)
def test_github_repo(remote: str, expected: str) -> None:
    assert github_repo(remote) == expected


def test_commit_requires_explicit_paths(tmp_path: Path) -> None:
    with pytest.raises(ReleaseError, match="git.paths is empty"):
        stage_and_commit(tmp_path, (), "release", dry_run=True)
