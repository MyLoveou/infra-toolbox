from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class GpuAdapter:
    id: str
    name: str
    vendor: str = "unknown"
    kind: str = "unknown"
    memory_total: int | None = None
    memory_used: int | None = None
    driver: str | None = None
    pnp_id: str | None = None
    pci_bus: str | None = None
    uuid: str | None = None
    capabilities: list[str] = field(default_factory=list)
    display_connected: bool | None = None
    power_state: str | None = None
    utilization: float | None = None
    temperature: float | None = None
    display_active: str | None = None
    source: str = ""
    confidence: str = "medium"


@dataclass
class GpuInfo:
    adapters: list[GpuAdapter] = field(default_factory=list)
    active: dict[str, Any] = field(default_factory=dict)
    hybrid: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    platform: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["schema_version"] = "1.0"
        payload["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        payload["adapters"] = [asdict(adapter) for adapter in self.adapters]
        return payload
