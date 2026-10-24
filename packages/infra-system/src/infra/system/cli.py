from __future__ import annotations

import argparse
import json
import shutil
import time
from typing import Any

from .errors import SystemInfoError
from .gpu import collect_gpu
from .models import GpuInfo
from .system import collect_system, format_bytes

SECTIONS = ("system", "cpu", "memory", "disk", "gpu")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="infra-system",
        description="Query system, device, and multi-GPU information.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    info = sub.add_parser("info", help="show system and optionally GPU information")
    info.add_argument("--json", action="store_true", help="machine-readable output")
    info.add_argument("--section", default=",".join(SECTIONS))
    info.add_argument("--deep", action="store_true", help="include optional render/policy probes")

    gpu = sub.add_parser("gpu", help="show GPU adapters and active paths")
    gpu.add_argument("--json", action="store_true", help="machine-readable output")
    gpu.add_argument("--deep", action="store_true", help="include optional render/policy probes")

    doctor = sub.add_parser("doctor", help="show available native probes")
    doctor.add_argument("--json", action="store_true")
    return parser


def _sections(value: str) -> list[str]:
    selected = [part.strip() for part in value.split(",") if part.strip()]
    invalid = sorted(set(selected) - set(SECTIONS))
    if invalid:
        raise SystemInfoError(f"unknown section(s): {', '.join(invalid)}")
    return selected


def _print_gpu(gpu: GpuInfo) -> None:
    if not gpu.adapters:
        print("GPU adapters: none detected")
    for adapter in gpu.adapters:
        print(
            f"- {adapter.id} | {adapter.vendor} | {adapter.kind} | {adapter.name}"
        )
        details = []
        if adapter.memory_total:
            details.append(f"vram={format_bytes(adapter.memory_total)}")
        if adapter.memory_used:
            details.append(f"used={format_bytes(adapter.memory_used)}")
        if adapter.driver:
            details.append(f"driver={adapter.driver}")
        if adapter.power_state:
            details.append(f"power={adapter.power_state}")
        if adapter.display_connected is not None:
            details.append(f"display={adapter.display_connected}")
        if adapter.utilization is not None:
            details.append(f"util={adapter.utilization:g}%")
        if details:
            print("  " + " ".join(details))
    for key in ("display", "render", "compute"):
        value = gpu.active.get(key, {})
        print(f"{key}: {value.get('id')} (source={value.get('source')}, confidence={value.get('confidence')})")
    hybrid = gpu.hybrid
    print(
        "hybrid: "
        f"supported={hybrid.get('supported')} "
        f"automatic={hybrid.get('automatic_switching')} "
        f"policy={hybrid.get('policy')}"
    )
    if gpu.warnings:
        for warning in gpu.warnings:
            print(f"warning: {warning}")


def _info(args: argparse.Namespace) -> int:
    selected = _sections(args.section)
    data: dict[str, Any] = collect_system(deep=args.deep)
    gpu_info = None
    if "gpu" in selected:
        gpu_info = collect_gpu(deep=args.deep)
        data["gpu"] = gpu_info.to_dict()
    data = {key: value for key, value in data.items() if key in selected}
    data["schema_version"] = "1.0"
    data["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    for section, values in data.items():
        if section in ("schema_version", "generated_at"):
            continue
        if section == "gpu" and gpu_info is not None:
            print("[gpu]")
            _print_gpu(gpu_info)
            continue
        print(f"[{section}]")
        for key, value in values.items():
            print(f"  {key}: {value}")
    return 0


def _gpu(args: argparse.Namespace) -> int:
    gpu = collect_gpu(deep=args.deep)
    if args.json:
        print(json.dumps(gpu.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_gpu(gpu)
    return 0


def _doctor(args: argparse.Namespace) -> int:
    commands = (
        "nvidia-smi",
        "rocm-smi",
        "lspci",
        "glxinfo",
        "vulkaninfo",
        "prime-select",
        "switcherooctl",
        "system_profiler",
        "powershell",
    )
    data = {command: shutil.which(command) for command in commands}
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        for command, path in data.items():
            print(f"{command}: {path or 'unavailable'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "info":
            return _info(args)
        if args.command == "gpu":
            return _gpu(args)
        return _doctor(args)
    except (SystemInfoError, OSError, ValueError) as exc:
        print(f"[system] error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
