"""纯 IP 规则模型：CIDR 集合、规则解析、快照与产物记录。"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from infra.netguard.errors import ApplyError, SourceError

Network = ipaddress.IPv4Network | ipaddress.IPv6Network
IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

SCHEMA_VERSION = 1


def utc_now_iso() -> str:
    """当前 UTC 时间的 ISO 8601 文本。"""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def networks_digest(networks: Iterable[str]) -> str:
    """规范化网段列表的内容摘要。"""
    text = "\n".join(sorted(networks))
    return sha256(text.encode("utf-8")).hexdigest()


def _parse_network(item: str | Network) -> Network:
    if isinstance(item, (ipaddress.IPv4Network, ipaddress.IPv6Network)):
        return item
    if not isinstance(item, str):
        raise TypeError(f"CIDR 必须是字符串或网络对象：{item!r}")
    text = item.strip()
    if not text:
        raise ValueError("CIDR 不能为空")
    try:
        return ipaddress.ip_network(text, strict=False)
    except ValueError as exc:
        raise ValueError(f"无效 CIDR：{item!r}") from exc


def _collapse(networks: Iterable[Network]) -> tuple[Network, ...]:
    items = list(networks)
    v4 = [item for item in items if item.version == 4]
    v6 = [item for item in items if item.version == 6]
    collapsed: list[Network] = []
    collapsed.extend(ipaddress.collapse_addresses(v4))
    collapsed.extend(ipaddress.collapse_addresses(v6))
    collapsed.sort(key=lambda item: (item.version, int(item.network_address), item.prefixlen))
    return tuple(collapsed)


class CidrSet:
    """不可变的 IPv4 / IPv6 CIDR 集合；同族内自动合并相邻或包含的网段。"""

    __slots__ = ("_networks",)

    def __init__(self, items: Iterable[str | Network] = ()) -> None:
        self._networks = _collapse(_parse_network(item) for item in items)

    def __iter__(self) -> Iterator[Network]:
        return iter(self._networks)

    def __len__(self) -> int:
        return len(self._networks)

    def __bool__(self) -> bool:
        return bool(self._networks)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, CidrSet) and self._networks == other._networks

    def __hash__(self) -> int:
        return hash(self._networks)

    def __repr__(self) -> str:
        return f"CidrSet({self.to_list()!r})"

    def __contains__(self, value: object) -> bool:
        return self.contains(value)  # type: ignore[arg-type]

    def contains(self, value: str | IpAddress) -> bool:
        """判断一个 IP 是否属于集合。"""
        if isinstance(value, str):
            try:
                address = ipaddress.ip_address(value.strip())
            except ValueError as exc:
                raise ValueError(f"无效 IP：{value!r}") from exc
        elif isinstance(value, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
            address = value
        else:
            raise TypeError("contains() 只接受 IP 字符串或地址对象")
        for network in self._networks:
            if network.version == address.version and address in network:
                return True
        return False

    def union(self, other: CidrSet) -> CidrSet:
        if not isinstance(other, CidrSet):
            return NotImplemented  # type: ignore[return-value]
        return CidrSet((*self._networks, *other._networks))

    def intersection(self, other: CidrSet) -> CidrSet:
        if not isinstance(other, CidrSet):
            return NotImplemented  # type: ignore[return-value]
        result: list[Network] = []
        for left in self._networks:
            for right in other._networks:
                if left.version != right.version:
                    continue
                if left.subnet_of(right):  # type: ignore[arg-type]
                    result.append(left)
                elif right.subnet_of(left):  # type: ignore[arg-type]
                    result.append(right)
        return CidrSet(result)

    def difference(self, other: CidrSet) -> CidrSet:
        if not isinstance(other, CidrSet):
            return NotImplemented  # type: ignore[return-value]
        pieces: list[Network] = list(self._networks)
        for remove in other._networks:
            remaining: list[Network] = []
            for piece in pieces:
                if piece.version != remove.version or not piece.overlaps(remove):
                    remaining.append(piece)
                elif remove == piece or remove.supernet_of(piece):  # type: ignore[arg-type]
                    continue
                else:
                    remaining.extend(piece.address_exclude(remove))  # type: ignore[arg-type]
            pieces = remaining
        return CidrSet(pieces)

    def to_list(self) -> list[str]:
        return [str(network) for network in self._networks]

    def to_text(self) -> str:
        return "\n".join(self.to_list())

    @classmethod
    def from_text(cls, text: str) -> CidrSet:
        """解析每行一个 CIDR 的文本；支持整行或行尾 `#` 注释。"""
        items: list[str] = []
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if line:
                items.append(line)
        return cls(items)


@dataclass(frozen=True)
class RuleDiff:
    """有效拦截集的前后差异。"""

    added: CidrSet
    removed: CidrSet

    @property
    def is_empty(self) -> bool:
        return not self.added and not self.removed


@dataclass(frozen=True)
class RuleSet:
    """解析后的规则：`allow` 优先于 `block`，未命中则放行。"""

    allow: CidrSet
    block: CidrSet
    sources: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "block", self.block.difference(self.allow))

    @classmethod
    def from_cidrs(
        cls,
        *,
        block: Iterable[str | Network],
        allow: Iterable[str | Network] = (),
        sources: Iterable[str] = (),
    ) -> RuleSet:
        allow_set = CidrSet(allow)
        block_set = CidrSet(block)
        return cls(allow=allow_set, block=block_set, sources=tuple(sources))

    def decision(self, ip: str) -> str:
        """返回 `allow`、`block` 或 `default`。"""
        if self.allow.contains(ip):
            return "allow"
        if self.block.contains(ip):
            return "block"
        return "default"

    def diff(self, previous: RuleSet) -> RuleDiff:
        return RuleDiff(
            added=self.block.difference(previous.block),
            removed=previous.block.difference(self.block),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "allow": self.allow.to_list(),
            "block": self.block.to_list(),
            "sources": list(self.sources),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RuleSet:
        return cls(
            allow=CidrSet(data.get("allow", [])),
            block=CidrSet(data.get("block", [])),
            sources=tuple(str(item) for item in data.get("sources", [])),
        )


@dataclass(frozen=True)
class SourceSnapshot:
    """一次成功抓取的不可变快照。"""

    source_id: str
    kind: str
    origin: str
    fetched_at: str
    content_sha256: str
    networks: tuple[str, ...]
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def cidr_set(self) -> CidrSet:
        return CidrSet(self.networks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "source_id": self.source_id,
            "kind": self.kind,
            "origin": self.origin,
            "fetched_at": self.fetched_at,
            "content_sha256": self.content_sha256,
            "networks": list(self.networks),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceSnapshot:
        if data.get("schema_version") != SCHEMA_VERSION:
            raise SourceError("快照 schema_version 不受支持")
        try:
            networks = tuple(str(item) for item in data["networks"])
            canonical = tuple(CidrSet(networks).to_list())
            source_id = str(data["source_id"])
            kind = str(data["kind"])
            origin = str(data["origin"])
            fetched_at = str(data["fetched_at"])
            digest = str(data["content_sha256"])
            metadata = data.get("metadata", {})
        except (KeyError, TypeError, ValueError) as exc:
            raise SourceError(f"快照结构无效：{exc}") from exc
        if not isinstance(metadata, dict):
            raise SourceError("快照 metadata 必须是对象")
        if networks != canonical:
            raise SourceError("快照网段未规范化或顺序不一致")
        if networks_digest(networks) != digest:
            raise SourceError("快照内容摘要不匹配")
        return cls(
            source_id=source_id,
            kind=kind,
            origin=origin,
            fetched_at=fetched_at,
            content_sha256=digest,
            networks=networks,
            metadata=dict(metadata),
        )


@dataclass(frozen=True)
class ArtifactFile:
    name: str
    content: str


@dataclass(frozen=True)
class RenderedArtifact:
    target: str
    policy: str
    files: tuple[ArtifactFile, ...]
    digest: str
    metadata: dict[str, Any] = field(default_factory=dict)


def artifact_digest(files: Iterable[ArtifactFile]) -> str:
    """产物内容摘要，与文件名和内容相关。"""
    parts: list[str] = []
    for item in files:
        parts.append(item.name)
        parts.append(str(len(item.content)))
        parts.append(item.content)
    return sha256("\x00".join(parts).encode("utf-8")).hexdigest()


def build_artifact(
    *,
    target: str,
    policy: str,
    files: Iterable[ArtifactFile],
    metadata: dict[str, Any] | None = None,
) -> RenderedArtifact:
    file_tuple = tuple(files)
    return RenderedArtifact(
        target=target,
        policy=policy,
        files=file_tuple,
        digest=artifact_digest(file_tuple),
        metadata=dict(metadata or {}),
    )


@dataclass(frozen=True)
class AppliedFile:
    name: str
    path: str
    existed: bool
    backup: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "existed": self.existed,
            "backup": self.backup,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppliedFile:
        backup = data.get("backup")
        return cls(
            name=str(data["name"]),
            path=str(data["path"]),
            existed=bool(data["existed"]),
            backup=str(backup) if backup is not None else None,
        )


@dataclass(frozen=True)
class ApplyRecord:
    """一次成功应用的结果，用于状态展示、幂等判断和回滚。"""

    target: str
    policy: str
    artifact_digest: str
    blocked: tuple[str, ...]
    allowed: tuple[str, ...]
    sources: dict[str, str]
    applied_at: str
    backup_dir: str
    files: tuple[AppliedFile, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "target": self.target,
            "policy": self.policy,
            "artifact_digest": self.artifact_digest,
            "blocked": list(self.blocked),
            "allowed": list(self.allowed),
            "sources": dict(self.sources),
            "applied_at": self.applied_at,
            "backup_dir": self.backup_dir,
            "files": [item.to_dict() for item in self.files],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ApplyRecord:
        if data.get("schema_version") != SCHEMA_VERSION:
            raise ApplyError("应用记录 schema_version 不受支持")
        try:
            return cls(
                target=str(data["target"]),
                policy=str(data["policy"]),
                artifact_digest=str(data["artifact_digest"]),
                blocked=tuple(str(item) for item in data.get("blocked", [])),
                allowed=tuple(str(item) for item in data.get("allowed", [])),
                sources={
                    str(key): str(value)
                    for key, value in dict(data.get("sources", {})).items()
                },
                applied_at=str(data["applied_at"]),
                backup_dir=str(data["backup_dir"]),
                files=tuple(AppliedFile.from_dict(item) for item in data.get("files", [])),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ApplyError(f"应用记录结构无效：{exc}") from exc
