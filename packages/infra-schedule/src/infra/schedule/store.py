"""任务与运行状态的落盘：定义、状态、日志与运行锁。"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from infra.schedule.models import Job

ENV_ROOT = "INFRA_SCHEDULE_ROOT"
LOCK_STALE_SECONDS = 6 * 3600


def root() -> Path:
    """状态根目录：默认 %LOCALAPPDATA%\\infra\\schedule，可用环境变量覆盖。"""
    override = os.environ.get(ENV_ROOT)
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "infra" / "schedule"


def jobs_dir() -> Path:
    path = root() / "jobs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def state_dir() -> Path:
    path = root() / "state"
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    path = root() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def job_path(name: str) -> Path:
    return jobs_dir() / f"{name}.json"


def state_path(name: str) -> Path:
    return state_dir() / f"{name}.json"


def log_path(name: str) -> Path:
    return logs_dir() / f"{name}.log"


def save_job(job: Job) -> Path:
    path = job_path(job.name)
    path.write_text(
        json.dumps(job.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path


def load_job(name: str) -> Job:
    path = job_path(name)
    if not path.is_file():
        raise FileNotFoundError(f"任务不存在：{name}（先 infra-schedule add）")
    return Job.from_dict(json.loads(path.read_text(encoding="utf-8")))


def list_jobs() -> list[Job]:
    jobs: list[Job] = []
    for path in sorted(jobs_dir().glob("*.json")):
        try:
            jobs.append(Job.from_dict(json.loads(path.read_text(encoding="utf-8"))))
        except (ValueError, KeyError):
            continue
    return jobs


def remove_job(name: str) -> None:
    job_path(name).unlink(missing_ok=True)
    state_path(name).unlink(missing_ok=True)


def read_state(name: str) -> dict[str, Any]:
    path = state_path(name)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def write_state(name: str, state: dict[str, Any]) -> None:
    path = state_path(name)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def append_log(name: str, message: str, *, max_bytes: int = 2 * 1024 * 1024) -> Path:
    """追加一行日志；超过 max_bytes 时切成 .1 备份。"""
    path = log_path(name)
    if path.is_file() and path.stat().st_size > max_bytes:
        backup = path.with_suffix(".log.1")
        backup.unlink(missing_ok=True)
        path.rename(backup)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"[{stamp}] {message}\n")
    return path


def acquire_lock(name: str, *, pid: int | None = None, now: float | None = None) -> Path | None:
    """抢占运行锁；已有未过期锁时返回 None。"""
    path = state_dir() / f"{name}.lock"
    now = time.time() if now is None else now
    if path.is_file():
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
            started = float(info.get("started", 0))
        except (json.JSONDecodeError, OSError, TypeError, ValueError):
            started = 0
        if started and now - started < LOCK_STALE_SECONDS:
            return None
        path.unlink(missing_ok=True)
    payload = json.dumps({"pid": pid or os.getpid(), "started": now})
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(payload)
    return path


def release_lock(path: Path | None) -> None:
    if path is not None:
        path.unlink(missing_ok=True)
