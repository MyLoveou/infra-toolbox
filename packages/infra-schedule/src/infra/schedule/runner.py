"""到期判定与执行：抢锁 → 判到期 → 跑子进程（带超时）→ 写状态与日志。"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import Any

from infra.schedule import store
from infra.schedule.models import Job

SKIP_EXIT = 0
TIMEOUT_EXIT = 124
LOCKED_EXIT = 75
CREATE_NO_WINDOW = 0x08000000


def is_due(state: dict[str, Any], interval_hours: float, now: float | None = None) -> bool:
    """上次成功距今是否已达到间隔；从未成功过则视为到期。"""
    now = time.time() if now is None else now
    last = state.get("last_success")
    if not last:
        return True
    try:
        return (now - float(last)) >= interval_hours * 3600
    except (TypeError, ValueError):
        return True


def next_due(state: dict[str, Any], interval_hours: float) -> float | None:
    last = state.get("last_success")
    if not last:
        return None
    try:
        return float(last) + interval_hours * 3600
    except (TypeError, ValueError):
        return None


def _merged_env(job: Job) -> dict[str, str]:
    env = dict(os.environ)
    env.update(job.env)
    return env


def run_job(
    job: Job, *, force: bool = False, now: float | None = None, dry_run: bool = False
) -> int:
    """执行一次任务；返回子进程退出码（跳过=0，超时=124，正在运行=75）。"""
    started = time.time() if now is None else now
    state = store.read_state(job.name)
    if not force and not is_due(state, job.interval_hours, started):
        state["last_skipped"] = started
        store.write_state(job.name, state)
        store.append_log(job.name, f"[skip] 未到期（间隔 {job.interval_hours}h）")
        return SKIP_EXIT

    if dry_run:
        store.append_log(job.name, f"[dry-run] 将执行：{' '.join(job.command)}")
        return SKIP_EXIT

    lock = store.acquire_lock(job.name, now=started)
    if lock is None:
        state["last_locked"] = started
        store.write_state(job.name, state)
        store.append_log(job.name, "[lock] 上一次运行尚未结束，跳过")
        return LOCKED_EXIT

    command_line = " ".join(job.command)
    store.append_log(job.name, f"[start] {command_line}")
    state["last_start"] = started
    state["runs"] = int(state.get("runs") or 0) + 1
    store.write_state(job.name, state)

    flags = CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        completed = subprocess.run(
            job.command,
            cwd=job.cwd or None,
            env=_merged_env(job),
            capture_output=True,
            text=True,
            timeout=job.timeout_minutes * 60,
            creationflags=flags,
            check=False,
        )
        code = completed.returncode
        if completed.stdout:
            store.append_log(job.name, f"[stdout] {completed.stdout.strip()[-4000:]}")
        if completed.stderr:
            store.append_log(job.name, f"[stderr] {completed.stderr.strip()[-4000:]}")
    except subprocess.TimeoutExpired:
        code = TIMEOUT_EXIT
        store.append_log(job.name, f"[timeout] 超过 {job.timeout_minutes} 分钟，已终止")
    except OSError as error:
        code = 127
        store.append_log(job.name, f"[error] 无法启动：{error}")
    finally:
        store.release_lock(lock)

    finished = time.time()
    state = store.read_state(job.name)
    state["last_exit"] = code
    state["last_finished"] = finished
    state["last_duration_s"] = round(finished - started, 2)
    if code == 0:
        state["last_success"] = finished
        state["last_error"] = ""
    else:
        state["last_error"] = f"exit {code}"
    store.write_state(job.name, state)
    store.append_log(job.name, f"[done] exit={code} 用时 {finished - started:.1f}s")
    return code
