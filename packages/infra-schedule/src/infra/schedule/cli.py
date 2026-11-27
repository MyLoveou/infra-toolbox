"""命令行：add / install / uninstall / run / list / status / remove。"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
import time
from pathlib import Path
from typing import Any

from infra.schedule import store, windtask
from infra.schedule.models import Job, format_interval, parse_interval
from infra.schedule.runner import is_due, next_due, run_job


def _split_command(text: str) -> list[str]:
    parts = shlex.split(text, posix=sys.platform != "win32")
    return [part.strip('"') for part in parts if part.strip()]


def _python_program() -> str:
    """优先用 pythonw.exe，避免计划任务弹出控制台窗口。"""
    current = Path(sys.executable)
    quiet = current.with_name("pythonw.exe")
    return str(quiet) if sys.platform == "win32" and quiet.is_file() else str(current)


def _iso(value: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(value)))
    except (TypeError, ValueError):
        return "—"


def _status_row(job: Job) -> dict[str, Any]:
    state = store.read_state(job.name)
    due = next_due(state, job.interval_hours)
    return {
        "name": job.name,
        "interval": format_interval(job.interval_hours),
        "due_now": is_due(state, job.interval_hours),
        "last_success": _iso(state.get("last_success")),
        "last_exit": state.get("last_exit"),
        "next_due": _iso(due) if due else "立即",
        "runs": state.get("runs", 0),
        "log": str(store.log_path(job.name)),
    }


def cmd_add(args: argparse.Namespace) -> int:
    command = _split_command(args.command)
    if not command:
        print("--command 不能为空", file=sys.stderr)
        return 2
    try:
        interval = parse_interval(args.every)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    job = Job(
        name=args.name,
        command=command,
        interval_hours=interval,
        cwd=args.cwd or "",
        timeout_minutes=args.timeout,
        description=args.description or "",
    )
    path = store.save_job(job)
    print(f"已定义任务 {job.name}（每 {format_interval(interval)}）→ {path}")
    print(f"下一步：infra-schedule install --name {job.name}")
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    job = store.load_job(args.name)
    arguments = f"-m infra.schedule run --name {job.name}"
    output = windtask.install(job, _python_program(), arguments, daily_at=args.at)
    print(output or f"已注册计划任务 {windtask.task_name(job.name)}")
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    print(windtask.uninstall(args.name))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    job = store.load_job(args.name)
    return run_job(job, force=args.force, dry_run=args.dry_run)


def cmd_list(args: argparse.Namespace) -> int:
    jobs = store.list_jobs()
    if args.json:
        print(json.dumps([_status_row(job) for job in jobs], ensure_ascii=False, indent=2))
        return 0
    if not jobs:
        print(
            '还没有定义任务。示例：infra-schedule add --name website-backup --every 10d --command "powershell -File pull.ps1"'
        )
        return 0
    print(f"{'名称':<20}{'间隔':<8}{'上次成功':<18}{'下次到期':<18}退出码")
    for job in jobs:
        row = _status_row(job)
        print(
            f"{row['name']:<20}{row['interval']:<8}{row['last_success']:<18}"
            f"{row['next_due']:<18}{row['last_exit'] if row['last_exit'] is not None else '—'}"
        )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    job = store.load_job(args.name)
    row = _status_row(job)
    if args.json:
        print(json.dumps(row, ensure_ascii=False, indent=2))
        return 0
    for key, value in row.items():
        print(f"{key:<14}{value}")
    print(f"{'task':<14}{windtask.query(job.name) or '未注册'}")
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    if args.with_task:
        windtask.uninstall(args.name)
    store.remove_job(args.name)
    print(f"已删除任务定义 {args.name}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="infra-schedule",
        description="定时任务基础能力：定义、到期判定、执行、状态与计划任务注册。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="定义任务")
    add.add_argument("--name", required=True)
    add.add_argument("--every", required=True, help="间隔：30m / 6h / 10d / 2w")
    add.add_argument("--command", required=True, help="要执行的命令（用引号包起来）")
    add.add_argument("--cwd", default="")
    add.add_argument("--timeout", type=int, default=120, help="超时分钟数，默认 120")
    add.add_argument("--description", default="")
    add.set_defaults(func=cmd_add)

    install = sub.add_parser("install", help="注册到 Windows 计划任务（登录 + 每日）")
    install.add_argument("--name", required=True)
    install.add_argument("--at", default="12:30", help="每日触发时间，默认 12:30")
    install.set_defaults(func=cmd_install)

    uninstall = sub.add_parser("uninstall", help="取消计划任务注册")
    uninstall.add_argument("--name", required=True)
    uninstall.set_defaults(func=cmd_uninstall)

    run = sub.add_parser("run", help="按到期规则执行一次（计划任务调用这个）")
    run.add_argument("--name", required=True)
    run.add_argument("--force", action="store_true", help="忽略到期判定，立即执行")
    run.add_argument("--dry-run", action="store_true", help="只打印将要执行的命令")
    run.set_defaults(func=cmd_run)

    listing = sub.add_parser("list", help="列出任务与状态")
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(func=cmd_list)

    status = sub.add_parser("status", help="查看单个任务")
    status.add_argument("--name", required=True)
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    remove = sub.add_parser("remove", help="删除任务定义")
    remove.add_argument("--name", required=True)
    remove.add_argument("--with-task", action="store_true", help="同时取消计划任务注册")
    remove.set_defaults(func=cmd_remove)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as error:
        print(str(error), file=sys.stderr)
        return 2
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1
