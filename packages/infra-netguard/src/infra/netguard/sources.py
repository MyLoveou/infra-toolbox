"""通用来源：内联列表、纯文本 CIDR 列表、JSON 对象数组。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Iterable
from typing import Any, Protocol

from infra.netguard._version import VERSION
from infra.netguard.errors import ConfigError, SourceError
from infra.netguard.model import CidrSet, SourceSnapshot, networks_digest, utc_now_iso

HTTP_TIMEOUT = 20.0
MAX_BYTES = 5 * 1024 * 1024
USER_AGENT = f"infra-netguard/{VERSION}"


class Source(Protocol):
    """来源适配器协议：持有已校验配置，`fetch` 只返回快照。"""

    def fetch(self) -> SourceSnapshot:
        """抓取并解析来源。"""
        ...


def fetch_url(url: str, *, timeout: float = HTTP_TIMEOUT, max_bytes: int = MAX_BYTES) -> bytes:
    """用标准库 HTTP 抓取；自动遵循环境变量与系统代理。"""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain;q=0.9, */*;q=0.1",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        raise SourceError(f"抓取失败：{url} 返回 HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SourceError(f"抓取失败：{url}：{exc}") from exc
    if len(data) > max_bytes:
        raise SourceError(f"抓取失败：{url} 响应超过 {max_bytes} 字节")
    return data


def _decode(data: bytes, url: str) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SourceError(f"来源不是有效 UTF-8 文本：{url}") from exc


def _metadata(*, license_text: str | None = None, observed_at: str | None = None) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    if license_text:
        metadata["license"] = license_text
    if observed_at:
        metadata["observed_at"] = observed_at
    return metadata


def _make_snapshot(
    *,
    source_id: str,
    kind: str,
    origin: str,
    networks: Iterable[str],
    metadata: dict[str, Any],
) -> SourceSnapshot:
    canonical = tuple(CidrSet(networks).to_list())
    return SourceSnapshot(
        source_id=source_id,
        kind=kind,
        origin=origin,
        fetched_at=utc_now_iso(),
        content_sha256=networks_digest(canonical),
        networks=canonical,
        metadata=metadata,
    )


class StaticSource:
    """配置内联的来源，不联网。"""

    def __init__(
        self,
        source_id: str,
        cidrs: Iterable[str],
        *,
        license_text: str | None = None,
    ) -> None:
        self.source_id = source_id
        self._cidrs = tuple(cidrs)
        self._license = license_text

    def fetch(self) -> SourceSnapshot:
        try:
            return _make_snapshot(
                source_id=self.source_id,
                kind="static",
                origin="inline",
                networks=self._cidrs,
                metadata=_metadata(license_text=self._license),
            )
        except ValueError as exc:
            raise SourceError(f"来源 {self.source_id} 含无效 CIDR：{exc}") from exc


class HttpTextSource:
    """每行一个 CIDR 的 HTTP 文本来源。"""

    def __init__(
        self,
        source_id: str,
        url: str,
        *,
        timeout: float = HTTP_TIMEOUT,
        license_text: str | None = None,
    ) -> None:
        self.source_id = source_id
        self._url = url
        self._timeout = timeout
        self._license = license_text

    def fetch(self) -> SourceSnapshot:
        data = fetch_url(self._url, timeout=self._timeout)
        text = _decode(data, self._url)
        try:
            cidrs = CidrSet.from_text(text)
        except ValueError as exc:
            raise SourceError(f"来源 {self.source_id} 文本含无效 CIDR：{exc}") from exc
        return _make_snapshot(
            source_id=self.source_id,
            kind="http-text",
            origin=self._url,
            networks=cidrs.to_list(),
            metadata=_metadata(license_text=self._license),
        )


def _dig(data: Any, path: str, *, required: bool) -> Any:
    current = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            if required:
                raise SourceError(f"JSON 路径不存在：{path}")
            return None
        current = current[part]
    return current


class HttpJsonSource:
    """从 JSON 对象数组的指定字段取 CIDR，不使用通用 JSONPath。"""

    def __init__(
        self,
        source_id: str,
        url: str,
        *,
        list_path: str,
        fields: Iterable[str],
        observed_at_path: str | None = None,
        timeout: float = HTTP_TIMEOUT,
        license_text: str | None = None,
    ) -> None:
        self.source_id = source_id
        self._url = url
        self._list_path = list_path
        self._fields = tuple(fields)
        self._observed_at_path = observed_at_path
        self._timeout = timeout
        self._license = license_text

    def fetch(self) -> SourceSnapshot:
        data = fetch_url(self._url, timeout=self._timeout)
        try:
            payload = json.loads(_decode(data, self._url))
        except json.JSONDecodeError as exc:
            raise SourceError(f"来源 {self.source_id} 不是有效 JSON：{exc}") from exc
        items = _dig(payload, self._list_path, required=True)
        if not isinstance(items, list):
            raise SourceError(f"来源 {self.source_id} 的 {self._list_path!r} 不是数组")
        cidrs: list[str] = []
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise SourceError(f"来源 {self.source_id} 第 {index} 项不是对象")
            found = False
            for field in self._fields:
                value = item.get(field)
                if value is None:
                    continue
                if not isinstance(value, str):
                    raise SourceError(f"来源 {self.source_id} 第 {index} 项的 {field!r} 不是字符串")
                cidrs.append(value)
                found = True
            if not found:
                raise SourceError(
                    f"来源 {self.source_id} 第 {index} 项不含字段 {list(self._fields)!r}"
                )
        observed_at = None
        if self._observed_at_path:
            observed = _dig(payload, self._observed_at_path, required=False)
            if observed is not None:
                observed_at = str(observed)
        try:
            return _make_snapshot(
                source_id=self.source_id,
                kind="http-json",
                origin=self._url,
                metadata=_metadata(license_text=self._license, observed_at=observed_at),
                networks=cidrs,
            )
        except ValueError as exc:
            raise SourceError(f"来源 {self.source_id} 含无效 CIDR：{exc}") from exc


def build_source(
    *,
    source_id: str,
    kind: str,
    url: str | None = None,
    cidrs: Iterable[str] = (),
    list_path: str = "",
    fields: Iterable[str] = (),
    observed_at_path: str | None = None,
    timeout: float = HTTP_TIMEOUT,
    license_text: str | None = None,
) -> Source:
    """按类型构造内置来源；配置校验在 config 层完成。"""
    if kind == "static":
        return StaticSource(source_id, cidrs, license_text=license_text)
    if url is None:
        raise ConfigError(f"来源 {source_id} 缺少 url")
    if kind == "http-text":
        return HttpTextSource(source_id, url, timeout=timeout, license_text=license_text)
    if kind == "http-json":
        if not list_path:
            raise ConfigError(f"来源 {source_id} 缺少 list_path")
        if not tuple(fields):
            raise ConfigError(f"来源 {source_id} 缺少 fields")
        return HttpJsonSource(
            source_id,
            url,
            list_path=list_path,
            fields=fields,
            observed_at_path=observed_at_path,
            timeout=timeout,
            license_text=license_text,
        )
    raise ConfigError(f"不支持的来源类型：{kind}")
