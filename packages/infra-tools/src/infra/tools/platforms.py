"""把本机平台映射为清单里的 artifact.platform 标识。"""

from __future__ import annotations

import platform

_X64 = {"amd64", "x86_64", "x64"}
_ARM64 = {"arm64", "aarch64", "armv8l"}
_X86 = {"x86", "i386", "i686"}


def normalize_platform(system: str, machine: str) -> str:
    """把 (system, machine) 折叠成 family-arch；未知架构原样保留。"""
    family = {
        "windows": "windows",
        "darwin": "macos",
        "linux": "linux",
    }.get(system.strip().lower(), system.strip().lower() or "unknown")

    raw = machine.strip().lower()
    if raw in _X64:
        arch = "x64"
    elif raw in _ARM64:
        arch = "arm64"
    elif raw in _X86:
        arch = "x86"
    else:
        arch = raw or "unknown"
    return f"{family}-{arch}"


def current_platform() -> str:
    """当前运行平台的清单标识，例如 windows-x64。"""
    return normalize_platform(platform.system(), platform.machine())
