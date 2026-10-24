from __future__ import annotations

import ctypes
import os
import platform
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any


def _run(command: list[str], timeout: int = 10) -> str | None:
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _cpu_model() -> str | None:
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            return None
    if sys.platform == "darwin":
        output = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
        return output or None
    return platform.processor() or os.environ.get("PROCESSOR_IDENTIFIER")


def _windows_memory() -> dict[str, int] | None:
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return {"total": int(status.ullTotalPhys), "available": int(status.ullAvailPhys)}


def _linux_memory() -> dict[str, int] | None:
    try:
        values = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            key, raw = line.split(":", 1)
            values[key] = int(raw.strip().split()[0]) * 1024
    except (OSError, ValueError):
        return None
    total = values.get("MemTotal")
    available = values.get("MemAvailable") or values.get("MemFree")
    if not total:
        return None
    return {"total": total, "available": available}


def _macos_memory() -> dict[str, int] | None:
    output = _run(["sysctl", "-n", "hw.memsize"])
    if not output:
        return None
    try:
        return {"total": int(output), "available": None}
    except ValueError:
        return None


def memory_info() -> dict[str, int | None]:
    data = None
    if os.name == "nt":
        data = _windows_memory()
    elif sys.platform == "darwin":
        data = _macos_memory()
    else:
        data = _linux_memory()
    return data or {"total": None, "available": None}


def disk_info() -> dict[str, Any]:
    root = Path.home().anchor or "/"
    try:
        usage = shutil.disk_usage(root)
    except OSError:
        return {"root": root, "total": None, "used": None, "free": None}
    return {
        "root": root,
        "total": usage.total,
        "used": usage.used,
        "free": usage.free,
    }


def collect_system(deep: bool = False) -> dict[str, Any]:
    del deep
    return {
        "system": {
            "platform": platform.platform(),
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "processor": platform.processor() or None,
            "hostname": socket.gethostname(),
            "python": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "executable": sys.executable,
        },
        "cpu": {
            "model": _cpu_model(),
            "logical_cores": os.cpu_count(),
        },
        "memory": memory_info(),
        "disk": disk_info(),
    }


def format_bytes(value: int | None) -> str:
    if value is None:
        return "unknown"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"
