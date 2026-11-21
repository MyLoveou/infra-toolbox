"""infra-tools 命令行：只读地检查外部工具清单与本机安装状态。

本阶段只有只读命令（list / info / which / doctor / ui）。安装与启动是下一步，
它们必须建立在"清单可信、状态可查"之上，否则启动器不可信。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys

from .errors import InfraToolsError, ManifestError
from .install import install_tool
from .layout import find_executable
from .manifest import Manifest, find_manifest, load_manifest
from .platforms import current_platform
from .process import launch
from .process import status as run_status
from .process import stop as stop_tool
from .state import OUTPUT_SCHEMA, collect_findings, port_open, tool_payload
from .webui import serve as serve_ui

EXIT_OK = 0
EXIT_RUNTIME = 1
EXIT_MANIFEST = 3


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--manifest",
        metavar="PATH",
        help="tools.toml 路径；默认从当前目录向上查找",
    )
    common.add_argument("--json", action="store_true", help="输出机器可读 JSON")

    parser = argparse.ArgumentParser(
        prog="infra-tools",
        description="Inspect external tools declared in tools.toml.",
    )
    parser.add_argument("--version", action="version", version=f"infra-tools {OUTPUT_SCHEMA}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", parents=[common], help="列出清单里的工具")

    info = sub.add_parser("info", parents=[common], help="显示单个工具的完整信息")
    info.add_argument("tool")

    which = sub.add_parser("which", parents=[common], help="打印已安装工具的可执行文件路径")
    which.add_argument("tool")

    doctor = sub.add_parser("doctor", parents=[common], help="校验清单与本机安装状态")
    doctor.add_argument("--strict", action="store_true", help="把 warning 也当作失败")

    ui = sub.add_parser("ui", parents=[common], help="在本机启动只读面板")
    ui.add_argument("--host", default="127.0.0.1")
    ui.add_argument("--port", type=int, default=8787)
    ui.add_argument("--no-open", action="store_true", help="不自动打开浏览器")

    install = sub.add_parser("install", parents=[common], help="下载、校验并安装工具")
    install.add_argument("tool")
    install.add_argument("--force", action="store_true", help="覆盖已安装的版本")

    run = sub.add_parser("run", parents=[common], help="启动工具")
    run.add_argument("tool")
    run.add_argument("--supervise", action="store_true", help="绑定进程树，退出时一并回收")

    stop_cmd = sub.add_parser("stop", parents=[common], help="停止工具及其子进程")
    stop_cmd.add_argument("tool")

    status_cmd = sub.add_parser("status", parents=[common], help="查看工具运行状态")
    status_cmd.add_argument("tool")

    sub.add_parser("app", parents=[common], help="打开桌面启动器")

    serve_cmd = sub.add_parser("serve", parents=[common], help="启动本地 API 服务（供桌面窗口使用）")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=0, help="0 表示由系统分配")
    serve_cmd.add_argument("--token", default="", help="访问令牌；缺省随机生成")
    serve_cmd.add_argument("--no-open", action="store_true", help="服务就绪后不自动打开界面")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(argv)

    try:
        manifest = load_manifest(find_manifest(args.manifest))
    except ManifestError as exc:
        print(f"[tools] manifest error: {exc}", file=sys.stderr)
        return EXIT_MANIFEST

    try:
        if args.command == "list":
            return _list(args, manifest)
        if args.command == "info":
            return _info(args, manifest)
        if args.command == "which":
            return _which(args, manifest)
        if args.command == "ui":
            return serve_ui(manifest, host=args.host, port=args.port, open_browser=not args.no_open)
        if args.command == "app":
            from .app import main as run_app

            return run_app(str(manifest.path))
        if args.command == "serve":
            from .server import serve as serve_api

            return serve_api(
                manifest,
                host=args.host,
                port=args.port,
                token=args.token,
                open_browser=not args.no_open,
            )
        if args.command == "install":
            return _install(args, manifest)
        if args.command == "run":
            return _run(args, manifest)
        if args.command == "stop":
            return _stop(args, manifest)
        if args.command == "status":
            return _status(args, manifest)
        return _doctor(args, manifest)
    except InfraToolsError as exc:
        print(f"[tools] error: {exc}", file=sys.stderr)
        return EXIT_RUNTIME


def _print_table(rows: list[tuple[str, ...]]) -> None:
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    for row in rows:
        cells = [cell.ljust(width) for cell, width in zip(row, widths, strict=True)]
        print("  ".join(cells).rstrip())


def _list(args: argparse.Namespace, manifest: Manifest) -> int:
    platform_name = current_platform()
    payloads = [tool_payload(manifest, tool, platform_name) for tool in manifest.tools]

    if args.json:
        print(
            json.dumps(
                {
                    "schema_version": OUTPUT_SCHEMA,
                    "platform": platform_name,
                    "manifest": str(manifest.path),
                    "tools": payloads,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return EXIT_OK

    print(f"platform: {platform_name}")
    print(f"manifest: {manifest.path}")
    if not payloads:
        print("no tools declared")
        return EXIT_OK

    rows = [("id", "version", "kind", "status", "installed")]
    for payload in payloads:
        rows.append(
            (
                str(payload["id"]),
                str(payload["version"] or "-"),
                str(payload["kind"]),
                str(payload["status"]),
                "yes" if payload["installed"] else "no",
            )
        )
    print()
    _print_table(rows)
    return EXIT_OK


def _info(args: argparse.Namespace, manifest: Manifest) -> int:
    platform_name = current_platform()
    payload = tool_payload(manifest, manifest.tool(args.tool), platform_name)

    if args.json:
        print(
            json.dumps(
                {"schema_version": OUTPUT_SCHEMA, "platform": platform_name, "tool": payload},
                ensure_ascii=False,
                indent=2,
            )
        )
        return EXIT_OK

    print(f"{payload['id']}  {payload['title']}")
    for key in ("kind", "status", "version", "license", "homepage", "notes"):
        print(f"  {key}: {payload[key] or '-'}")
    print(f"  redistribute: {'yes' if payload['redistribute'] else 'no'}")
    print(f"  provides: {', '.join(payload['provides']) or '-'}")
    print(f"  consumed_by: {', '.join(payload['consumed_by']) or '-'}")

    service = payload["service"]
    if service["port"]:
        running = "yes" if payload["service_running"] else "no"
        print(f"  service: 127.0.0.1:{service['port']} (health: {service['health'] or '-'})")
        print(f"  service running: {running}")

    artifact = payload["artifact"]
    if artifact:
        size = int(artifact["size"] or 0)
        print(
            f"  artifact[{artifact['platform']}]: {artifact['archive']} "
            f"{size / 1024 / 1024:.1f} MB"
        )
        print(f"  sha256: {artifact['sha256'] or 'not pinned'}")
        print(f"  url: {artifact['url']}")
    else:
        print(f"  artifact[{platform_name}]: none")

    print(f"  installed: {'yes' if payload['installed'] else 'no'}")
    print(f"  install_dir: {payload['install_dir']}")
    print(f"  executable: {payload['executable'] or '-'}")
    return EXIT_OK


def _which(args: argparse.Namespace, manifest: Manifest) -> int:
    platform_name = current_platform()
    tool = manifest.tool(args.tool)
    executable = find_executable(manifest, tool, platform_name)
    if executable is None:
        print(
            f"[tools] {tool.id} is not installed for {platform_name}",
            file=sys.stderr,
        )
        return EXIT_RUNTIME

    if args.json:
        print(
            json.dumps(
                {
                    "schema_version": OUTPUT_SCHEMA,
                    "id": tool.id,
                    "version": tool.version,
                    "path": str(executable),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(str(executable))
    return EXIT_OK


def _install(args: argparse.Namespace, manifest: Manifest) -> int:
    tool = manifest.tool(args.tool)
    platform_name = current_platform()
    shown = {"percent": -1}

    def progress(stage: str, done: int, total: int) -> None:
        if args.json:
            return
        if stage == "download":
            if total:
                percent = int(done * 100 / total)
                if percent != shown["percent"]:
                    shown["percent"] = percent
                    print(f"\r[tools] downloading {percent:3d}%", end="", file=sys.stderr, flush=True)
            else:
                print(f"\r[tools] downloading {done / 1024 / 1024:.1f} MB", end="", file=sys.stderr, flush=True)
        else:
            print(f"\r[tools] {stage:<28}", end="", file=sys.stderr, flush=True)

    try:
        target = install_tool(
            manifest,
            tool,
            platform_name,
            force=args.force,
            on_progress=progress,
        )
    finally:
        if not args.json:
            print(file=sys.stderr)

    executable = find_executable(manifest, tool, platform_name)
    if args.json:
        print(
            json.dumps(
                {
                    "schema_version": OUTPUT_SCHEMA,
                    "id": tool.id,
                    "version": tool.version,
                    "install_dir": str(target),
                    "executable": str(executable) if executable else None,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"[tools] installed {tool.id} {tool.version} -> {target}")
    return EXIT_OK


def _run(args: argparse.Namespace, manifest: Manifest) -> int:
    tool = manifest.tool(args.tool)
    platform_name = current_platform()
    state = launch(manifest, tool, platform_name, supervise=args.supervise)

    if args.json:
        print(
            json.dumps(
                {
                    "schema_version": OUTPUT_SCHEMA,
                    "id": tool.id,
                    **state.to_dict(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"[tools] {tool.id} running, pid {state.pid}")
        if tool.service.port:
            print(
                f"[tools] local API on 127.0.0.1:{tool.service.port} "
                "may need enabling once inside the tool",
                file=sys.stderr,
            )
    return EXIT_OK


def _stop(args: argparse.Namespace, manifest: Manifest) -> int:
    tool = manifest.tool(args.tool)
    killed = stop_tool(manifest, tool)

    if args.json:
        print(
            json.dumps(
                {"schema_version": OUTPUT_SCHEMA, "id": tool.id, "stopped": killed},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"[tools] {tool.id}: " + ("stopped" if killed else "not running"))
    return EXIT_OK


def _status(args: argparse.Namespace, manifest: Manifest) -> int:
    tool = manifest.tool(args.tool)
    platform_name = current_platform()
    payload = run_status(manifest, tool, tool.service.port)
    payload["service_running"] = port_open(tool.service.port) if tool.service.port else None
    payload["schema_version"] = OUTPUT_SCHEMA

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return EXIT_OK

    if payload["running"]:
        minutes = int((payload["uptime_seconds"] or 0) // 60)
        print(f"{tool.id}: running, pid {payload['pid']}, {minutes} min")
    else:
        print(f"{tool.id}: not running")
    if tool.service.port:
        state = "up" if payload["service_running"] else "down"
        print(f"{tool.id}: service 127.0.0.1:{tool.service.port} {state}")
    exe = find_executable(manifest, tool, platform_name)
    print(f"{tool.id}: executable {exe or 'not installed'}")
    return EXIT_OK


def _doctor(args: argparse.Namespace, manifest: Manifest) -> int:
    platform_name = current_platform()
    findings = collect_findings(manifest, platform_name)
    errors = [item for item in findings if item["level"] == "error"]
    warnings = [item for item in findings if item["level"] == "warn"]

    if args.json:
        print(
            json.dumps(
                {
                    "schema_version": OUTPUT_SCHEMA,
                    "ok": not errors and not (args.strict and warnings),
                    "platform": platform_name,
                    "manifest": str(manifest.path),
                    "tools_root": str(manifest.tools_root),
                    "findings": findings,
                    "summary": {"errors": len(errors), "warnings": len(warnings)},
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"platform: {platform_name}")
        print(f"manifest: {manifest.path}")
        print(f"tools_root: {manifest.tools_root}")
        print()
        for item in findings:
            print(f"  [{item['level']:<5}] {item['tool']:<12} {item['message']}")
        print()
        print(f"summary: {len(errors)} error(s), {len(warnings)} warning(s)")

    if errors:
        return EXIT_MANIFEST
    if args.strict and warnings:
        return EXIT_MANIFEST
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
