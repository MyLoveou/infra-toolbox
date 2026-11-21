"""清单条目的不可变数据表示；字段含义见包 README 的清单契约。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Artifact:
    """某个平台上的一份可下载产物。"""

    platform: str
    url: str = ""
    archive: str = "none"
    size: int = 0
    sha256: str = ""
    exe: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "platform": self.platform,
            "url": self.url,
            "archive": self.archive,
            "size": self.size,
            "sha256": self.sha256,
            "exe": self.exe,
        }


@dataclass(frozen=True)
class Service:
    """工具对外暴露的本地服务契约；没有服务的工具留空即可。"""

    port: int | None = None
    health: str = ""
    api_base: str = ""
    requires_api_key: bool = False
    ui_url: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "port": self.port,
            "health": self.health,
            "api_base": self.api_base,
            "requires_api_key": self.requires_api_key,
            "ui_url": self.ui_url,
        }


@dataclass(frozen=True)
class LaunchSpec:
    """桌面类工具的窗口提示；用于把窗口提到前台，缺失则跳过。"""

    window_title: str = ""

    def to_dict(self) -> dict[str, object]:
        return {"window_title": self.window_title}


@dataclass(frozen=True)
class Tool:
    """清单里的一个外部工具。"""

    id: str
    title: str
    kind: str
    status: str
    version: str
    license: str
    redistribute: bool
    homepage: str = ""
    provides: tuple[str, ...] = ()
    consumed_by: tuple[str, ...] = ()
    notes: str = ""
    service: Service = field(default_factory=Service)
    launch: LaunchSpec = field(default_factory=LaunchSpec)
    artifacts: tuple[Artifact, ...] = ()

    def artifact_for(self, platform_name: str) -> Artifact | None:
        """按平台标识取产物；没有对应平台时返回 None。"""
        for artifact in self.artifacts:
            if artifact.platform == platform_name:
                return artifact
        return None

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "kind": self.kind,
            "status": self.status,
            "version": self.version,
            "license": self.license,
            "redistribute": self.redistribute,
            "homepage": self.homepage,
            "provides": list(self.provides),
            "consumed_by": list(self.consumed_by),
            "notes": self.notes,
            "service": self.service.to_dict(),
            "launch": self.launch.to_dict(),
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
        }
