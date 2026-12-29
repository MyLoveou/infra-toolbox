"""TOML 配置与内置预设加载；只做校验和装配，不抓取、不渲染。"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from infra.netguard.errors import ConfigError
from infra.netguard.model import CidrSet
from infra.netguard.sources import (
    HTTP_TIMEOUT,
    HttpJsonSource,
    HttpTextSource,
    Source,
    StaticSource,
)

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
SERVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@_.-]*$")
DEFAULT_MAX_ADDED = 100
DEFAULT_MAX_REMOVED = 100
BUILTIN_PRESET = "anthropic-crawlers"
SOURCE_KINDS = ("static", "http-text", "http-json")
TARGET_KINDS = ("nginx",)
TOP_LEVEL_KEYS = {"sources", "policies", "targets", "guard"}


@dataclass(frozen=True)
class SourceConfig:
    name: str
    kind: str
    url: str | None = None
    cidrs: tuple[str, ...] = ()
    list_path: str = ""
    fields: tuple[str, ...] = ()
    observed_at_path: str | None = None
    timeout: float = HTTP_TIMEOUT
    license: str | None = None


@dataclass(frozen=True)
class PolicyConfig:
    name: str
    block_sources: tuple[str, ...]
    allow: tuple[str, ...] = ()


@dataclass(frozen=True)
class TargetConfig:
    name: str
    kind: str = "nginx"
    response: int = 403
    output: str | None = None
    http_output: str | None = None
    server_output: str | None = None
    service: str = "nginx"


@dataclass(frozen=True)
class GuardConfig:
    max_added: int = DEFAULT_MAX_ADDED
    max_removed: int = DEFAULT_MAX_REMOVED


@dataclass
class Config:
    sources: dict[str, SourceConfig] = field(default_factory=dict)
    policies: dict[str, PolicyConfig] = field(default_factory=dict)
    targets: dict[str, TargetConfig] = field(default_factory=dict)
    guard: GuardConfig = field(default_factory=GuardConfig)


def _fail(where: str, message: str) -> ConfigError:
    return ConfigError(f"{where}：{message}")


def _check_keys(table: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise _fail(where, f"未知字段 {', '.join(unknown)}")


def _expect_table(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(where, "必须是表")
    return value


def _expect_str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _fail(where, "必须是非空字符串")
    return value.strip()


def _expect_optional_str(value: Any, where: str) -> str | None:
    if value is None:
        return None
    return _expect_str(value, where)


def _expect_str_list(value: Any, where: str, *, nonempty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _fail(where, "必须是字符串列表")
    items = tuple(item.strip() for item in value if item.strip())
    if nonempty and not items:
        raise _fail(where, "不能为空")
    return items


def _expect_timeout(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise _fail(where, "必须是正数")
    return float(value)


def _expect_non_negative_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _fail(where, "必须是非负整数")
    return value


def _expect_abs_path(value: Any, where: str) -> str:
    text = _expect_str(value, where)
    if "\x00" in text or "\n" in text or "\r" in text:
        raise _fail(where, "路径含非法字符")
    if not (text.startswith("/") or Path(text).is_absolute()):
        raise _fail(where, "必须是绝对路径")
    return text


def _expect_url(value: Any, where: str) -> str:
    text = _expect_str(value, where)
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise _fail(where, "只支持 http/https URL")
    return text


def _parse_source(name: str, raw: Any) -> SourceConfig:
    where = f"sources.{name}"
    if not NAME_RE.match(name):
        raise _fail(where, "名称只能包含字母、数字、下划线和连字符")
    table = _expect_table(raw, where)
    kind = _expect_str(table.get("kind"), f"{where}.kind")
    if kind not in SOURCE_KINDS:
        raise _fail(f"{where}.kind", f"不支持的类型 {kind!r}")
    allowed = {"kind", "license"}
    if kind == "static":
        allowed |= {"cidrs"}
    elif kind == "http-text":
        allowed |= {"url", "timeout"}
    else:
        allowed |= {"url", "timeout", "list_path", "fields", "observed_at_path"}
    _check_keys(table, allowed, where)
    license_text = _expect_optional_str(table.get("license"), f"{where}.license")
    if kind == "static":
        cidrs = _expect_str_list(table.get("cidrs"), f"{where}.cidrs")
        try:
            CidrSet(cidrs)
        except ValueError as exc:
            raise _fail(f"{where}.cidrs", str(exc)) from exc
        return SourceConfig(name=name, kind=kind, cidrs=cidrs, license=license_text)
    url = _expect_url(table.get("url"), f"{where}.url")
    timeout = HTTP_TIMEOUT
    if "timeout" in table:
        timeout = _expect_timeout(table["timeout"], f"{where}.timeout")
    if kind == "http-text":
        return SourceConfig(
            name=name, kind=kind, url=url, timeout=timeout, license=license_text
        )
    list_path = _expect_str(table.get("list_path"), f"{where}.list_path")
    fields = _expect_str_list(table.get("fields"), f"{where}.fields", nonempty=True)
    observed = _expect_optional_str(
        table.get("observed_at_path"), f"{where}.observed_at_path"
    )
    return SourceConfig(
        name=name,
        kind=kind,
        url=url,
        list_path=list_path,
        fields=fields,
        observed_at_path=observed,
        timeout=timeout,
        license=license_text,
    )


def _parse_policy(name: str, raw: Any, source_names: set[str]) -> PolicyConfig:
    where = f"policies.{name}"
    if not NAME_RE.match(name):
        raise _fail(where, "名称只能包含字母、数字、下划线和连字符")
    table = _expect_table(raw, where)
    _check_keys(table, {"block_sources", "allow"}, where)
    sources = _expect_str_list(
        table.get("block_sources"), f"{where}.block_sources", nonempty=True
    )
    for source_name in sources:
        if source_name not in source_names:
            raise _fail(f"{where}.block_sources", f"来源不存在：{source_name}")
    if len(set(sources)) != len(sources):
        raise _fail(f"{where}.block_sources", "来源不能重复")
    allow = _expect_str_list(table.get("allow", []), f"{where}.allow")
    try:
        CidrSet(allow)
    except ValueError as exc:
        raise _fail(f"{where}.allow", str(exc)) from exc
    return PolicyConfig(name=name, block_sources=sources, allow=allow)


def _parse_target(name: str, raw: Any) -> TargetConfig:
    where = f"targets.{name}"
    if not NAME_RE.match(name):
        raise _fail(where, "名称只能包含字母、数字、下划线和连字符")
    table = _expect_table(raw, where)
    _check_keys(
        table,
        {"kind", "response", "output", "http_output", "server_output", "service"},
        where,
    )
    kind = _expect_str(table.get("kind"), f"{where}.kind")
    if kind not in TARGET_KINDS:
        raise _fail(f"{where}.kind", f"v1 只支持 {', '.join(TARGET_KINDS)}")
    response = table.get("response", 403)
    if isinstance(response, bool) or not isinstance(response, int) or response not in {403, 451}:
        raise _fail(f"{where}.response", "只支持 403 或 451")
    service = _expect_str(table.get("service", "nginx"), f"{where}.service")
    if not SERVICE_RE.match(service):
        raise _fail(f"{where}.service", "服务名含非法字符")
    output = table.get("output")
    http_output = table.get("http_output")
    server_output = table.get("server_output")
    if response == 403:
        if http_output is not None or server_output is not None:
            raise _fail(where, "403 模式只能配置 output")
        path = _expect_abs_path(output, f"{where}.output")
        return TargetConfig(name=name, kind=kind, response=403, output=path, service=service)
    if output is not None:
        raise _fail(where, "451 模式不能配置 output，请用 http_output + server_output")
    http_path = _expect_abs_path(http_output, f"{where}.http_output")
    server_path = _expect_abs_path(server_output, f"{where}.server_output")
    if http_path == server_path:
        raise _fail(where, "http_output 与 server_output 不能相同")
    return TargetConfig(
        name=name,
        kind=kind,
        response=451,
        http_output=http_path,
        server_output=server_path,
        service=service,
    )


def _parse_guard(raw: Any) -> GuardConfig:
    table = _expect_table(raw, "guard")
    _check_keys(table, {"max_added", "max_removed"}, "guard")
    return GuardConfig(
        max_added=_expect_non_negative_int(
            table.get("max_added", DEFAULT_MAX_ADDED), "guard.max_added"
        ),
        max_removed=_expect_non_negative_int(
            table.get("max_removed", DEFAULT_MAX_REMOVED), "guard.max_removed"
        ),
    )


def _parse(text: str, label: str) -> Config:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{label} 不是有效 TOML：{exc}") from exc
    _check_keys(data, TOP_LEVEL_KEYS, label)
    sources_raw = _expect_table(data.get("sources", {}), "sources")
    policies_raw = _expect_table(data.get("policies", {}), "policies")
    targets_raw = _expect_table(data.get("targets", {}), "targets")
    sources = {name: _parse_source(name, raw) for name, raw in sources_raw.items()}
    policies = {
        name: _parse_policy(name, raw, set(sources)) for name, raw in policies_raw.items()
    }
    targets = {name: _parse_target(name, raw) for name, raw in targets_raw.items()}
    guard = _parse_guard(data.get("guard", {}))
    return Config(sources=sources, policies=policies, targets=targets, guard=guard)


def load_config(path: str | Path) -> Config:
    """读取并校验 TOML 配置。"""
    config_path = Path(path)
    if not config_path.is_file():
        raise ConfigError(f"配置文件不存在：{config_path}")
    try:
        text = config_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"无法读取配置：{config_path}：{exc}") from exc
    return _parse(text, str(config_path))


def builtin_presets() -> tuple[str, ...]:
    """列出随包内置的预设名。"""
    try:
        root = resources.files("infra.netguard").joinpath("presets")
        return tuple(sorted(item.name[:-5] for item in root.iterdir() if item.name.endswith(".toml")))
    except (FileNotFoundError, ModuleNotFoundError):
        return ()


def load_preset(preset: str) -> Config:
    """加载预设：已存在的文件路径，或内置预设名。"""
    candidate = Path(preset)
    if candidate.is_file():
        return load_config(candidate)
    if not NAME_RE.match(preset):
        raise ConfigError(f"预设名无效：{preset}")
    resource = resources.files("infra.netguard").joinpath("presets", f"{preset}.toml")
    if not resource.is_file():
        available = ", ".join(builtin_presets()) or "无"
        raise ConfigError(f"未找到预设：{preset}（内置预设：{available}）")
    try:
        text = resource.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"无法读取预设：{preset}：{exc}") from exc
    return _parse(text, f"preset:{preset}")


def make_source(config: SourceConfig) -> Source:
    """把已校验的来源配置装配成适配器。"""
    if config.kind == "static":
        return StaticSource(config.name, config.cidrs, license_text=config.license)
    if config.kind == "http-text":
        return HttpTextSource(
            config.name,
            config.url or "",
            timeout=config.timeout,
            license_text=config.license,
        )
    if config.kind == "http-json":
        return HttpJsonSource(
            config.name,
            config.url or "",
            list_path=config.list_path,
            fields=config.fields,
            observed_at_path=config.observed_at_path,
            timeout=config.timeout,
            license_text=config.license,
        )
    raise ConfigError(f"不支持的来源类型：{config.kind}")
