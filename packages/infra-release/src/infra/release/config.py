from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ReleaseError

CONFIG_NAME = ".infra-release.toml"


@dataclass(frozen=True)
class GitConfig:
    commit: bool = True
    push: bool = True
    tag: bool = True
    remote: str = "origin"
    paths: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class GithubConfig:
    release: bool = True
    generate_notes: bool = True
    draft: bool = False
    prerelease: bool = False
    api_url: str = "https://api.github.com"


@dataclass(frozen=True)
class ReleaseConfig:
    root: Path
    path: Path
    tag_prefix: str = "v"
    version_file: str = ""
    test_commands: tuple[str, ...] = field(default_factory=tuple)
    build_commands: tuple[str, ...] = field(default_factory=tuple)
    assets: tuple[str, ...] = field(default_factory=tuple)
    commit_message: str = "release: {tag}"
    notes: str = ""
    git: GitConfig = field(default_factory=GitConfig)
    github: GithubConfig = field(default_factory=GithubConfig)

    def read_version(self) -> str | None:
        if not self.version_file:
            return None
        path = self.root / self.version_file
        if not path.is_file():
            raise ReleaseError(f"version file not found: {path}")
        value = path.read_text(encoding="utf-8").strip()
        if not value:
            raise ReleaseError(f"version file is empty: {path}")
        value = value.splitlines()[0].strip()
        if self.tag_prefix and value.startswith(self.tag_prefix):
            value = value[len(self.tag_prefix) :]
        return value

    def resolve_tag(self, requested: str | None = None) -> str:
        version = self.read_version()
        if requested:
            tag = requested if requested.startswith(self.tag_prefix) else f"{self.tag_prefix}{requested}"
            if version:
                expected = f"{self.tag_prefix}{version}"
                if tag != expected:
                    raise ReleaseError(
                        f"tag {tag} does not match {self.version_file} ({version}); expected {expected}"
                    )
            return tag
        if not version:
            raise ReleaseError(
                f"no --tag supplied and release.version_file is not configured in {self.path}"
            )
        return f"{self.tag_prefix}{version}"


def _mapping(data: dict, key: str) -> dict:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ReleaseError(f"{key} must be a TOML table")
    return value


def _as_str(section: dict, key: str, default: str) -> str:
    value = section.get(key, default)
    if not isinstance(value, str):
        raise ReleaseError(f"{key} must be a string")
    return value


def _as_bool(section: dict, key: str, default: bool) -> bool:
    value = section.get(key, default)
    if not isinstance(value, bool):
        raise ReleaseError(f"{key} must be true or false")
    return value


def _as_strings(section: dict, key: str) -> tuple[str, ...]:
    value = section.get(key, [])
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ReleaseError(f"{key} must be an array of strings")
    return tuple(value)


def find_config(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for directory in (current, *current.parents):
        candidate = directory / CONFIG_NAME
        if candidate.is_file():
            return candidate
    raise ReleaseError(f"{CONFIG_NAME} not found; run from a configured project or use --config")


def load_config(path: Path | None = None, start: Path | None = None) -> ReleaseConfig:
    config_path = (path or find_config(start)).resolve()
    if not config_path.is_file():
        raise ReleaseError(f"config file not found: {config_path}")
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ReleaseError(f"invalid TOML in {config_path}: {exc}") from exc

    section = _mapping(data, "release")
    git = _mapping(data, "git")
    github = _mapping(data, "github")

    return ReleaseConfig(
        root=config_path.parent,
        path=config_path,
        tag_prefix=_as_str(section, "tag_prefix", "v"),
        version_file=_as_str(section, "version_file", ""),
        test_commands=_as_strings(section, "test_commands"),
        build_commands=_as_strings(section, "build_commands"),
        assets=_as_strings(section, "assets"),
        commit_message=_as_str(section, "commit_message", "release: {tag}"),
        notes=_as_str(section, "notes", ""),
        git=GitConfig(
            commit=_as_bool(git, "commit", True),
            push=_as_bool(git, "push", True),
            tag=_as_bool(git, "tag", True),
            remote=_as_str(git, "remote", "origin"),
            paths=_as_strings(git, "paths"),
        ),
        github=GithubConfig(
            release=_as_bool(github, "release", True),
            generate_notes=_as_bool(github, "generate_notes", True),
            draft=_as_bool(github, "draft", False),
            prerelease=_as_bool(github, "prerelease", False),
            api_url=_as_str(github, "api_url", "https://api.github.com").rstrip("/"),
        ),
    )
