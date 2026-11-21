"""工具进程的启动、存活判断与停止。

进程状态写在 <tools_root>/<id>/.run.json，和版本目录平级，所以升级或回滚版本
都不会丢掉"它在跑"这件事。停止用进程树杀死，避免只杀掉外壳、留下子进程。
"""

from __future__ import annotations

import calendar
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .errors import InfraToolsError
from .layout import find_executable, installation_dir
from .logs import open_log
from .manifest import Manifest
from .models import Tool

RUN_STATE = ".run.json"
IS_WINDOWS = sys.platform == "win32"

_JOB_HANDLES: list[Any] = []


@dataclass(frozen=True)
class RunState:
    """一次运行的可恢复描述。"""

    tool: str
    pid: int
    started_at: str
    exe: str
    log_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def state_path(manifest: Manifest, tool: Tool) -> Path:
    return manifest.tools_root / tool.id / RUN_STATE


def read_state(manifest: Manifest, tool: Tool) -> RunState | None:
    """读取运行状态；文件损坏时当作没有状态。"""
    path = state_path(manifest, tool)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return RunState(
            tool=str(data["tool"]),
            pid=int(data["pid"]),
            started_at=str(data["started_at"]),
            exe=str(data["exe"]),
            log_path=str(data.get("log_path", "")),
        )
    except (OSError, KeyError, ValueError):
        return None


def write_state(manifest: Manifest, tool: Tool, state: RunState) -> Path:
    path = state_path(manifest, tool)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def clear_state(manifest: Manifest, tool: Tool) -> None:
    state_path(manifest, tool).unlink(missing_ok=True)


def is_alive(pid: int) -> bool:
    """判断进程是否仍在运行。"""
    if pid <= 0:
        return False
    if IS_WINDOWS:
        return _windows_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def status(manifest: Manifest, tool: Tool, port: int | None = None) -> dict[str, Any]:
    """进程与端口的当前状态。"""
    state = read_state(manifest, tool)
    running = bool(state and is_alive(state.pid))
    if state and not running:
        clear_state(manifest, tool)
    return {
        "tool": tool.id,
        "running": running,
        "pid": state.pid if running and state else None,
        "started_at": state.started_at if running and state else None,
        "uptime_seconds": _uptime(state.started_at) if running and state else None,
        "log_path": state.log_path if running and state else None,
        "port": port,
    }


def launch(
    manifest: Manifest,
    tool: Tool,
    platform_name: str,
    *,
    supervise: bool = False,
) -> RunState:
    """启动工具；已在运行则直接返回现有状态。"""
    exe = find_executable(manifest, tool, platform_name)
    if exe is None:
        raise InfraToolsError(f"{tool.id} is not installed for {platform_name}")

    current = read_state(manifest, tool)
    if current and is_alive(current.pid):
        return current

    workdir = installation_dir(manifest, tool)
    log_file, log_handle = open_log(manifest, tool)
    options: dict[str, Any] = {
        "cwd": str(workdir),
        "close_fds": True,
        "stdout": log_handle,
        "stderr": subprocess.STDOUT,
    }
    if IS_WINDOWS:
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True

    try:
        process = subprocess.Popen([str(exe)], **options)
    finally:
        log_handle.close()
    if supervise and IS_WINDOWS:
        attach_to_job(process.pid)

    state = RunState(
        tool=tool.id,
        pid=process.pid,
        started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        exe=str(exe),
        log_path=str(log_file),
    )
    write_state(manifest, tool, state)
    return state


def stop(manifest: Manifest, tool: Tool, timeout: float = 8.0) -> bool:
    """停止工具及其子进程；返回是否真的杀掉了进程。"""
    state = read_state(manifest, tool)
    if state is None:
        return False
    if not is_alive(state.pid):
        clear_state(manifest, tool)
        return False

    if IS_WINDOWS:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(state.pid)],
            capture_output=True,
            check=False,
        )
    else:
        _signal_group(state.pid, signal.SIGTERM)
        if not _wait_gone(state.pid, timeout / 2):
            _signal_group(state.pid, signal.SIGKILL)

    _wait_gone(state.pid, timeout)
    clear_state(manifest, tool)
    return True


def attach_to_job(pid: int) -> Any | None:
    """把进程放进 KILL_ON_JOB_CLOSE 的 Job Object，父进程退出时一起回收。"""
    if not IS_WINDOWS:
        return None
    try:
        handle = _create_job()
        if handle is None:
            return None
        if not _assign(handle, pid):
            return None
        _JOB_HANDLES.append(handle)
        return handle
    except OSError:
        return None


def _signal_group(pid: int, sig: int) -> None:
    try:
        os.killpg(os.getpgid(pid), sig)
    except (ProcessLookupError, PermissionError):
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            return


def _wait_gone(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_alive(pid):
            return True
        time.sleep(0.1)
    return not is_alive(pid)


def _uptime(started_at: str) -> int | None:
    """started_at 是 UTC，必须按 UTC 解析，否则会整体偏移本地时区。"""
    try:
        started = calendar.timegm(time.strptime(started_at, "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:
        return None
    return max(0, int(time.time() - started))


def _windows_alive(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    access = 0x1000 | 0x00100000
    handle = kernel32.OpenProcess(access, False, pid)
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) == 0x102
    finally:
        kernel32.CloseHandle(handle)


def _create_job() -> Any:
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]

    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        return None

    info = ExtendedLimits()
    info.BasicLimitInformation.LimitFlags = 0x2000
    size = ctypes.sizeof(info)
    if not kernel32.SetInformationJobObject(handle, 9, ctypes.byref(info), size):
        return None
    return handle


def _assign(handle: Any, pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    process = kernel32.OpenProcess(0x0100 | 0x0800, False, pid)
    if not process:
        return False
    try:
        return bool(kernel32.AssignProcessToJobObject(handle, process))
    finally:
        kernel32.CloseHandle(process)
