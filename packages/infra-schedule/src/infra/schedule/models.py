"""任务定义与间隔解析。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

INTERVAL_PATTERN = re.compile(r"^(?P<value>\d+)(?P<unit>[smhdw])$")
UNIT_HOURS = {"s": 1 / 3600, "m": 1 / 60, "h": 1, "d": 24, "w": 168}


def parse_interval(text: str) -> float:
    """把 `30m` / `6h` / `10d` / `2w` 解析成小时数。"""
    raw = text.strip().lower()
    match = INTERVAL_PATTERN.match(raw)
    if not match:
        raise ValueError(f"间隔格式不支持：{text!r}（示例：30m、6h、10d、2w）")
    value = int(match.group("value"))
    if value <= 0:
        raise ValueError(f"间隔必须大于 0：{text!r}")
    return value * UNIT_HOURS[match.group("unit")]


def format_interval(hours: float) -> str:
    """把小时数格式化回人类可读形式（用于状态展示）。"""
    if hours >= 24 and hours % 24 == 0:
        return f"{int(hours // 24)}d"
    if hours >= 1 and hours == int(hours):
        return f"{int(hours)}h"
    minutes = hours * 60
    if minutes == int(minutes):
        return f"{int(minutes)}m"
    return f"{hours:.2f}h"


@dataclass
class Job:
    """一个定时任务：做什么、多久一次、超时多久。"""

    name: str
    command: list[str]
    interval_hours: float
    cwd: str = ""
    timeout_minutes: int = 120
    env: dict[str, str] = field(default_factory=dict)
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "command": list(self.command),
            "interval_hours": self.interval_hours,
            "cwd": self.cwd,
            "timeout_minutes": self.timeout_minutes,
            "env": dict(self.env),
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Job:
        command = data.get("command")
        if not isinstance(command, list) or not command:
            raise ValueError("command 必须是非空数组（逐参数给出，不经过 shell）")
        interval = data.get("interval_hours")
        if not isinstance(interval, (int, float)) or interval <= 0:
            raise ValueError("interval_hours 必须是正数")
        return cls(
            name=str(data["name"]),
            command=[str(item) for item in command],
            interval_hours=float(interval),
            cwd=str(data.get("cwd") or ""),
            timeout_minutes=int(data.get("timeout_minutes") or 120),
            env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
            description=str(data.get("description") or ""),
        )
