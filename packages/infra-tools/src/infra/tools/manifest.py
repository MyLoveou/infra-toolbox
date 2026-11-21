"""tools.toml 的加载与契约校验。

清单一律在加载时全量校验：字段缺失、格式错误、id 重复都在这里一次报全，
而不是留给运行期逐个踩。校验通过后返回不可变的 Manifest。
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .errors import ManifestError
from .models import Artifact, LaunchSpec, Service, Tool

SCHEMA_VERSION = 1
MANIFEST_NAME = "tools.toml"
MANIFEST_ENV = "INFRA_TOOLS_MANIFEST"
DEFAULT_TOOLS_ROOT = ".tools"

KINDS = ("desktop-gui", "web-ui", "cli", "service")
STATUSES = ("active", "planned")
ARCHIVES = ("zip", "tar.gz", "none")

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


@dataclass(frozen=True)
class Manifest:
    """一份已校验的工具清单。"""

    path: Path
    tools_root: Path
    tools: tuple[Tool, ...]

    def tool(self, tool_id: str) -> Tool:
        """按 id 取工具；不存在时抛出 ManifestError。"""
        for tool in self.tools:
            if tool.id == tool_id:
                return tool
        known = ", ".join(tool.id for tool in self.tools) or "none"
        raise ManifestError(f"unknown tool: {tool_id} (known: {known})")


def find_manifest(start: str | Path | None = None) -> Path:
    """定位 tools.toml：显式环境变量优先，其次从起始目录向上查找。"""
    override = os.environ.get(MANIFEST_ENV)
    if override:
        candidate = Path(override).expanduser()
        if not candidate.is_file():
            raise ManifestError(f"{MANIFEST_ENV} points to a missing file: {candidate}")
        return candidate.resolve()

    current = Path(start or Path.cwd()).resolve()
    for directory in (current, *current.parents):
        candidate = directory / MANIFEST_NAME
        if candidate.is_file():
            return candidate
    raise ManifestError(
        f"no {MANIFEST_NAME} found from {current}; pass --manifest or set {MANIFEST_ENV}"
    )


def load_manifest(path: str | Path) -> Manifest:
    """读取并校验清单文件。"""
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError(f"cannot read {target}: {exc}") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ManifestError(f"invalid TOML in {target}: {exc}") from exc
    return parse_manifest(data, target.resolve())


def parse_manifest(data: dict[str, Any], path: Path) -> Manifest:
    """把已解析的 TOML 数据校验并转成 Manifest。"""
    problems: list[str] = []

    schema = data.get("schema_version")
    if schema != SCHEMA_VERSION:
        problems.append(f"schema_version must be {SCHEMA_VERSION} (got {schema!r})")

    raw_root = data.get("tools_root", DEFAULT_TOOLS_ROOT)
    if not isinstance(raw_root, str) or not raw_root.strip():
        problems.append("tools_root must be a non-empty string")
        raw_root = DEFAULT_TOOLS_ROOT
    tools_root = (path.parent / raw_root).resolve()

    raw_tools = data.get("tool", [])
    if not isinstance(raw_tools, list):
        problems.append("tool must be an array of tables")
        raw_tools = []

    tools: list[Tool] = []
    seen_ids: set[str] = set()
    for index, raw_tool in enumerate(raw_tools):
        if not isinstance(raw_tool, dict):
            problems.append(f"tool[{index}] must be a table")
            continue
        tool = _parse_tool(raw_tool, index, problems, seen_ids)
        if tool is not None:
            tools.append(tool)

    if problems:
        raise ManifestError("\n".join(problems))
    return Manifest(path=path, tools_root=tools_root, tools=tuple(tools))


def _parse_tool(
    raw: dict[str, Any],
    index: int,
    problems: list[str],
    seen_ids: set[str],
) -> Tool | None:
    tool_id = _string(raw, "id", f"tool[{index}]", problems)
    if not tool_id:
        return None
    where = f"tool[{tool_id}]"

    if not _ID_PATTERN.match(tool_id):
        problems.append(f"{where}.id must match [a-z0-9][a-z0-9._-]*")
    if tool_id in seen_ids:
        problems.append(f"duplicate tool id: {tool_id}")
    seen_ids.add(tool_id)

    title = _string(raw, "title", where, problems)
    kind = _string(raw, "kind", where, problems)
    if kind and kind not in KINDS:
        problems.append(f"{where}.kind must be one of: {', '.join(KINDS)}")

    status = _string(raw, "status", where, problems, required=False, default="active")
    if status not in STATUSES:
        problems.append(f"{where}.status must be one of: {', '.join(STATUSES)}")

    version = _string(raw, "version", where, problems, required=False)
    if status == "active" and not version:
        problems.append(f"{where}.version is required when status is active")

    license_name = _string(raw, "license", where, problems)
    redistribute = _boolean(raw, "redistribute", where, problems)
    homepage = _string(raw, "homepage", where, problems, required=False)
    notes = _string(raw, "notes", where, problems, required=False)
    provides = _string_list(raw, "provides", where, problems)
    consumed_by = _string_list(raw, "consumed_by", where, problems)

    service = _parse_service(raw.get("service", {}), where, problems)
    launch = _parse_launch(raw.get("launch", {}), where, problems)
    artifacts = _parse_artifacts(raw.get("artifact", []), where, problems)

    return Tool(
        id=tool_id,
        title=title,
        kind=kind,
        status=status,
        version=version,
        license=license_name,
        redistribute=redistribute,
        homepage=homepage,
        provides=provides,
        consumed_by=consumed_by,
        notes=notes,
        service=service,
        launch=launch,
        artifacts=artifacts,
    )


def _parse_launch(raw: Any, where: str, problems: list[str]) -> LaunchSpec:
    if raw is None:
        return LaunchSpec()
    if not isinstance(raw, dict):
        problems.append(f"{where}.launch must be a table")
        return LaunchSpec()
    scope = f"{where}.launch"
    window_title = _string(raw, "window_title", scope, problems, required=False)
    return LaunchSpec(window_title=window_title)


def _parse_service(raw: Any, where: str, problems: list[str]) -> Service:
    if raw is None:
        return Service()
    if not isinstance(raw, dict):
        problems.append(f"{where}.service must be a table")
        return Service()

    scope = f"{where}.service"
    port = _integer(raw, "port", scope, problems, minimum=1, maximum=65535)
    health = _string(raw, "health", scope, problems, required=False)
    api_base = _string(raw, "api_base", scope, problems, required=False)
    requires_api_key = _boolean(raw, "requires_api_key", scope, problems, required=False)
    ui_url = _string(raw, "ui_url", scope, problems, required=False)

    if health and not health.startswith(("http://", "https://")):
        problems.append(f"{scope}.health must be an http(s) URL")
    if api_base and not api_base.startswith(("http://", "https://")):
        problems.append(f"{scope}.api_base must be an http(s) URL")
    if ui_url and not is_loopback_url(ui_url):
        problems.append(f"{scope}.ui_url must point at 127.0.0.1, ::1 or localhost")

    return Service(
        port=port,
        health=health,
        api_base=api_base,
        requires_api_key=requires_api_key,
        ui_url=ui_url,
    )


def is_loopback_url(url: str) -> bool:
    """只允许回环地址，避免清单被写成任意跳转。"""
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and (parts.hostname or "") in LOOPBACK_HOSTS


def _parse_artifacts(raw: Any, where: str, problems: list[str]) -> tuple[Artifact, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        problems.append(f"{where}.artifact must be an array of tables")
        return ()

    artifacts: list[Artifact] = []
    seen_platforms: set[str] = set()
    for index, item in enumerate(raw):
        scope = f"{where}.artifact[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{scope} must be a table")
            continue

        platform_name = _string(item, "platform", scope, problems)
        if platform_name:
            if platform_name in seen_platforms:
                problems.append(f"duplicate artifact platform: {platform_name}")
            seen_platforms.add(platform_name)

        url = _string(item, "url", scope, problems)
        if url and not url.startswith("https://"):
            problems.append(f"{scope}.url must use https")

        archive = _string(item, "archive", scope, problems, required=False, default="zip")
        if archive not in ARCHIVES:
            problems.append(f"{scope}.archive must be one of: {', '.join(ARCHIVES)}")

        size = _integer(item, "size", scope, problems, minimum=0, default=0)
        sha256 = _string(item, "sha256", scope, problems, required=False)
        if sha256 and not _SHA256_PATTERN.match(sha256):
            problems.append(f"{scope}.sha256 must be 64 lowercase hex characters")
        exe = _string(item, "exe", scope, problems, required=False)

        artifacts.append(
            Artifact(
                platform=platform_name,
                url=url,
                archive=archive,
                size=size,
                sha256=sha256,
                exe=exe,
            )
        )
    return tuple(artifacts)


def _string(
    mapping: dict[str, Any],
    key: str,
    where: str,
    problems: list[str],
    *,
    required: bool = True,
    default: str = "",
) -> str:
    value = mapping.get(key, default)
    if value is None:
        value = default
    if not isinstance(value, str):
        problems.append(f"{where}.{key} must be a string")
        return default
    if required and not value.strip():
        problems.append(f"{where}.{key} must not be empty")
    return value


def _boolean(
    mapping: dict[str, Any],
    key: str,
    where: str,
    problems: list[str],
    *,
    required: bool = True,
    default: bool = False,
) -> bool:
    if key not in mapping:
        if required:
            problems.append(f"{where}.{key} is required")
        return default
    value = mapping[key]
    if not isinstance(value, bool):
        problems.append(f"{where}.{key} must be true or false")
        return default
    return value


def _integer(
    mapping: dict[str, Any],
    key: str,
    where: str,
    problems: list[str],
    *,
    minimum: int | None = None,
    maximum: int | None = None,
    default: int | None = None,
) -> int | None:
    if key not in mapping:
        return default
    value = mapping[key]
    if isinstance(value, bool) or not isinstance(value, int):
        problems.append(f"{where}.{key} must be an integer")
        return default
    if minimum is not None and value < minimum:
        problems.append(f"{where}.{key} must be >= {minimum}")
    if maximum is not None and value > maximum:
        problems.append(f"{where}.{key} must be <= {maximum}")
    return value


def _string_list(
    mapping: dict[str, Any],
    key: str,
    where: str,
    problems: list[str],
) -> tuple[str, ...]:
    value = mapping.get(key, [])
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        problems.append(f"{where}.{key} must be an array of strings")
        return ()
    return tuple(value)
