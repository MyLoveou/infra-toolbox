from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .models import GpuAdapter, GpuInfo

VENDOR_IDS = {
    "0x8086": "intel",
    "0x10de": "nvidia",
    "0x1002": "amd",
    "0x106b": "apple",
}


def _run(command: list[str], timeout: int = 20) -> str | None:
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
    return result.stdout


def _int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _vendor_from_text(text: str) -> str:
    lowered = text.lower()
    if "nvidia" in lowered or "geforce" in lowered or "quadro" in lowered:
        return "nvidia"
    if "amd" in lowered or "radeon" in lowered or "ati" in lowered:
        return "amd"
    if "intel" in lowered or "iris" in lowered or "uhd" in lowered:
        return "intel"
    if "apple" in lowered:
        return "apple"
    return "unknown"


def _vendor_from_pnp(pnp: str | None) -> str:
    if not pnp:
        return "unknown"
    match = re.search(r"VEN_([0-9A-Fa-f]{4})", pnp)
    if not match:
        return "unknown"
    return VENDOR_IDS.get(f"0x{match.group(1).lower()}", "unknown")


def _kind_from_text(text: str) -> str:
    lowered = text.lower()
    if any(token in lowered for token in ("rtx", "geforce", "quadro", "radeon rx", "radeon pro", "firepro", "arc a", "arc b")):
        return "discrete"
    if any(token in lowered for token in ("intel", "iris", "uhd", "radeon graphics", "vega")):
        return "integrated"
    if "apple" in lowered:
        return "integrated"
    return "unknown"


def _parse_size(value: str | None) -> int | None:
    if not value:
        return None
    match = re.search(r"([\d.]+)\s*(GB|MB|TB)", value, re.IGNORECASE)
    if not match:
        return None
    amount = float(match.group(1))
    unit = match.group(2).upper()
    factor = {"MB": 1024**2, "GB": 1024**3, "TB": 1024**4}[unit]
    return int(amount * factor)


def _match_adapter(adapters: list[GpuAdapter], text: str | None, pnp: str | None = None) -> GpuAdapter | None:
    if pnp:
        lowered = pnp.lower()
        for adapter in adapters:
            if adapter.pnp_id and adapter.pnp_id.lower() == lowered:
                return adapter
        for adapter in adapters:
            if adapter.pnp_id and lowered in adapter.pnp_id.lower():
                return adapter
    if not text:
        return None
    lowered = text.lower().strip()
    candidates = []
    for adapter in adapters:
        name = adapter.name.lower().strip()
        if name and (name in lowered or lowered in name):
            candidates.append(adapter)
        elif name:
            name_parts = [part for part in name.split() if len(part) > 3]
            if name_parts and all(part in lowered for part in name_parts[:3]):
                candidates.append(adapter)
    return max(candidates, key=lambda item: len(item.name), default=None)


def parse_nvidia_csv(output: str) -> list[dict[str, Any]]:
    rows = []
    for line in output.splitlines():
        values = [value.strip() for value in line.split(",")]
        if len(values) < 9:
            continue
        rows.append(
            {
                "index": values[0],
                "uuid": values[1],
                "name": values[2],
                "pci_bus": values[3],
                "memory_total": _int(values[4]) * 1024**2 if _int(values[4]) else None,
                "memory_used": _int(values[5]) * 1024**2 if _int(values[5]) else None,
                "utilization": _float(values[6]),
                "temperature": _float(values[7]),
                "driver": values[8],
                "display_active": values[9] if len(values) > 9 else None,
            }
        )
    return rows


def _query_nvidia() -> list[dict[str, Any]]:
    output = _run(
        [
            "nvidia-smi",
            (
                "--query-gpu=index,uuid,name,pci.bus_id,memory.total,memory.used,"
                "utilization.gpu,temperature.gpu,driver_version,display_active"
            ),
            "--format=csv,noheader,nounits",
        ]
    )
    return parse_nvidia_csv(output) if output else []


def _query_nvidia_compute() -> list[dict[str, str]]:
    output = _run(
        [
            "nvidia-smi",
            "--query-compute-apps=gpu_uuid,pid,process_name,used_memory",
            "--format=csv,noheader,nounits",
        ]
    )
    if not output:
        return []
    rows = []
    for line in output.splitlines():
        values = [value.strip() for value in line.split(",")]
        if len(values) >= 2:
            rows.append({"uuid": values[0], "pid": values[1], "process": values[2] if len(values) > 2 else ""})
    return rows


def _enrich_nvidia(adapters: list[GpuAdapter]) -> None:
    rows = _query_nvidia()
    if not rows:
        return
    for row in rows:
        adapter = None
        pci = row.get("pci_bus")
        if pci:
            for item in adapters:
                if item.pci_bus and pci.lower().replace("00000000:", "").lower().endswith(
                    item.pci_bus.lower().split(":")[-1]
                ):
                    adapter = item
                    break
        if adapter is None:
            adapter = _match_adapter(adapters, row.get("name"))
        if adapter is None and len(adapters) == 1:
            adapter = adapters[0]
        if adapter is None:
            continue
        adapter.vendor = "nvidia"
        adapter.kind = "discrete"
        adapter.memory_total = row.get("memory_total") or adapter.memory_total
        adapter.memory_used = row.get("memory_used")
        adapter.utilization = row.get("utilization")
        adapter.temperature = row.get("temperature")
        adapter.driver = row.get("driver") or adapter.driver
        adapter.pci_bus = row.get("pci_bus") or adapter.pci_bus
        adapter.uuid = row.get("uuid")
        adapter.display_active = row.get("display_active")
        adapter.source = "nvidia-smi"
        adapter.confidence = "high"
        if "cuda" not in adapter.capabilities:
            adapter.capabilities.append("cuda")


def _windows_display_devices() -> list[dict[str, str]]:
    if os.name != "nt":
        return []
    from ctypes import wintypes

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("DeviceName", wintypes.WCHAR * 32),
            ("DeviceString", wintypes.WCHAR * 128),
            ("StateFlags", wintypes.DWORD),
            ("DeviceID", wintypes.WCHAR * 128),
            ("DeviceKey", wintypes.WCHAR * 128),
        ]

    devices = []
    index = 0
    user32 = ctypes.windll.user32
    while True:
        device = DISPLAY_DEVICEW()
        device.cb = ctypes.sizeof(DISPLAY_DEVICEW)
        if not user32.EnumDisplayDevicesW(None, index, ctypes.byref(device), 0):
            break
        if device.StateFlags & 0x1:
            devices.append(
                {
                    "name": device.DeviceString,
                    "device_id": device.DeviceID,
                    "device_name": device.DeviceName,
                }
            )
        index += 1
    return devices


def _windows_adapters() -> list[GpuAdapter]:
    script = (
        "Get-CimInstance Win32_VideoController | "
        "Select-Object Name,DriverVersion,PNPDeviceID,AdapterRAM,"
        "CurrentHorizontalResolution,CurrentVerticalResolution | ConvertTo-Json -Compress"
    )
    output = _run(["powershell", "-NoProfile", "-Command", script], timeout=30)
    if not output:
        return []
    try:
        data = json.loads(output)
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = [data]
    adapters = []
    for item in data:
        name = str(item.get("Name") or "Unknown GPU")
        pnp = item.get("PNPDeviceID")
        memory = _int(item.get("AdapterRAM"))
        adapters.append(
            GpuAdapter(
                id=str(pnp or name),
                name=name,
                vendor=_vendor_from_pnp(str(pnp)) if pnp else _vendor_from_text(name),
                kind=_kind_from_text(name),
                memory_total=memory,
                driver=item.get("DriverVersion"),
                pnp_id=str(pnp) if pnp else None,
                display_connected=bool(item.get("CurrentHorizontalResolution")),
                source="Win32_VideoController",
                confidence="medium",
            )
        )
    return adapters


def parse_lspci(output: str) -> list[dict[str, str]]:
    adapters = []
    lines = output.splitlines()
    current: dict[str, str] | None = None
    for line in lines:
        match = re.match(
            r"^([0-9a-fA-F:.]+)\s+(?:VGA compatible controller|3D controller|Display controller).*?:\s*(.+)$",
            line,
        )
        if match:
            name = re.sub(r"\s*\[[0-9a-fA-F]{4}:[0-9a-fA-F]{4}\].*$", "", match.group(2)).strip()
            name = re.sub(r"\s*\(rev .*?\)$", "", name).strip()
            current = {"pci": match.group(1), "name": name}
            adapters.append(current)
            continue
        if current and "Kernel driver in use:" in line:
            current["driver"] = line.split("Kernel driver in use:", 1)[1].strip()
    return adapters


def _linux_display_connected(pci: str) -> bool | None:
    device = Path("/sys/bus/pci/devices") / pci
    drm = device / "drm"
    if not drm.is_dir():
        return None
    for card in drm.glob("card[0-9]*"):
        for connector in Path("/sys/class/drm").glob(f"{card.name}-*"):
            status = connector / "status"
            try:
                if status.read_text(encoding="utf-8").strip() == "connected":
                    return True
            except OSError:
                continue
    return False


def _linux_adapters() -> list[GpuAdapter]:
    output = _run(["lspci", "-Dnnk"])
    rows = parse_lspci(output) if output else []
    if not rows:
        for device in sorted(Path("/sys/class/drm").glob("card[0-9]*/device")):
            pci = device.resolve().name
            vendor = "unknown"
            try:
                vendor_id = (device / "vendor").read_text(encoding="utf-8").strip()
                vendor = VENDOR_IDS.get(vendor_id, "unknown")
            except OSError:
                pass
            rows.append({"pci": pci, "name": f"{vendor} GPU"})
    adapters = []
    seen = set()
    for row in rows:
        pci = row.get("pci", "")
        if pci in seen:
            continue
        seen.add(pci)
        device = Path("/sys/bus/pci/devices") / pci
        boot_vga = None
        power_state = None
        try:
            boot_vga = (device / "boot_vga").read_text(encoding="utf-8").strip() == "1"
        except OSError:
            pass
        try:
            power_state = (device / "power" / "runtime_status").read_text(encoding="utf-8").strip()
        except OSError:
            pass
        name = row.get("name", "Unknown GPU")
        adapters.append(
            GpuAdapter(
                id=pci or name,
                name=name,
                vendor=_vendor_from_text(name),
                kind=_kind_from_text(name),
                driver=row.get("driver"),
                pci_bus=pci,
                display_connected=boot_vga if boot_vga is not None else _linux_display_connected(pci),
                power_state=power_state,
                source="lspci" if output else "sysfs",
                confidence="high" if output else "low",
            )
        )
    return adapters


def parse_macos_profiler(data: dict[str, Any]) -> list[GpuAdapter]:
    adapters = []
    sections = data.get("SPDisplaysDataType", [])
    if isinstance(sections, dict):
        sections = [sections]
    for section in sections:
        for item in section.get("spdisplays_ndrvs", []) or []:
            name = str(item.get("spdisplays_name") or item.get("_name") or "Unknown GPU")
            online = str(item.get("spdisplays_online", "")).lower() in ("spdisplays_yes", "yes", "true")
            adapters.append(
                GpuAdapter(
                    id=f"mac:{name}",
                    name=name,
                    vendor=_vendor_from_text(name),
                    kind=_kind_from_text(name),
                    memory_total=_parse_size(item.get("spdisplays_vram")),
                    driver=item.get("spdisplays_driver_version"),
                    display_connected=online,
                    source="system_profiler",
                    confidence="medium",
                )
            )
    return adapters


def _macos_adapters() -> list[GpuAdapter]:
    output = _run(["system_profiler", "SPDisplaysDataType", "-json"], timeout=30)
    if not output:
        return []
    try:
        return parse_macos_profiler(json.loads(output))
    except json.JSONDecodeError:
        return []


def _active_display(adapters: list[GpuAdapter]) -> dict[str, Any]:
    if os.name == "nt":
        devices = _windows_display_devices()
        for device in devices:
            adapter = _match_adapter(adapters, device.get("name"), device.get("device_id"))
            if adapter:
                return {"id": adapter.id, "source": "EnumDisplayDevices", "confidence": "high"}
    if sys.platform == "darwin":
        for adapter in adapters:
            if adapter.display_connected:
                return {"id": adapter.id, "source": "system_profiler", "confidence": "medium"}
    for adapter in adapters:
        if adapter.display_connected:
            return {"id": adapter.id, "source": "sysfs", "confidence": "medium"}
    return {"id": None, "source": None, "confidence": "low"}


def _active_render(adapters: list[GpuAdapter]) -> dict[str, Any]:
    if sys.platform.startswith("linux") and shutil.which("glxinfo"):
        output = _run(["glxinfo", "-B"])
        if output:
            match = re.search(r"OpenGL renderer string:\s*(.+)", output)
            if match:
                adapter = _match_adapter(adapters, match.group(1))
                if adapter:
                    return {"id": adapter.id, "source": "glxinfo", "confidence": "medium"}
    return {"id": None, "source": None, "confidence": "low"}


def _active_compute(adapters: list[GpuAdapter]) -> dict[str, Any]:
    rows = _query_nvidia_compute()
    if not rows:
        return {"id": None, "source": None, "confidence": "low"}
    uuids = {row["uuid"] for row in rows}
    for adapter in adapters:
        if adapter.uuid in uuids:
            return {"id": adapter.id, "source": "nvidia-smi pmon", "confidence": "high", "processes": len(rows)}
    return {"id": None, "source": None, "confidence": "low"}


def _prime_policy(deep: bool) -> str | None:
    if not deep:
        return None
    if shutil.which("prime-select"):
        output = _run(["prime-select", "query"])
        if output:
            return output.strip()
    if shutil.which("switcherooctl"):
        output = _run(["switcherooctl", "list"])
        if output:
            return output.strip()
    return None


def _hybrid_info(adapters: list[GpuAdapter], deep: bool) -> dict[str, Any]:
    kinds = {adapter.kind for adapter in adapters}
    supported = "integrated" in kinds and "discrete" in kinds
    automatic = None
    if sys.platform == "darwin":
        automatic = supported
    policy = _prime_policy(deep)
    return {
        "supported": supported,
        "automatic_switching": automatic,
        "policy": policy,
        "source": "switcheroo-control" if policy else None,
    }


def collect_gpu(deep: bool = False) -> GpuInfo:
    warnings: list[str] = []
    if os.name == "nt":
        adapters = _windows_adapters()
    elif sys.platform == "darwin":
        adapters = _macos_adapters()
    else:
        adapters = _linux_adapters()

    _enrich_nvidia(adapters)
    if not adapters:
        warnings.append("no GPU adapters were detected")

    sources = sorted({adapter.source for adapter in adapters if adapter.source})
    active = {
        "display": _active_display(adapters),
        "render": _active_render(adapters),
        "compute": _active_compute(adapters),
    }
    hybrid = _hybrid_info(adapters, deep)
    return GpuInfo(
        adapters=adapters,
        active=active,
        hybrid=hybrid,
        warnings=warnings,
        sources=sources,
        platform=sys.platform,
    )
