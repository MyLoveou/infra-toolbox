"""Windows 计划任务注册：生成 XML（登录触发 + 每日触发 + 错过补跑）并调用 schtasks。"""

from __future__ import annotations

import os
import subprocess
import tempfile
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from infra.schedule.models import Job

TASK_PREFIX = "infra"
CREATE_NO_WINDOW = 0x08000000


def task_name(name: str) -> str:
    return f"{TASK_PREFIX}\\{name}"


def current_user() -> str:
    """当前用户标识（DOMAIN\\user）。

    计划任务必须绑定具体用户：`LogonTrigger` 不带 `UserId` 意味着"任何用户登录都触发"，
    注册这种任务需要管理员权限，普通账户会直接拿到 Access denied。
    """
    domain = os.environ.get("USERDOMAIN", "")
    name = os.environ.get("USERNAME", "")
    return f"{domain}\\{name}" if domain and name else name


def start_boundary(daily_at: str, today: date | None = None) -> str:
    """把 `HH:MM` 补成计划任务要求的完整时间；已带 T 的原样返回。"""
    text = daily_at.strip()
    if "T" in text:
        return text
    day = today or date.today()
    return f"{day.isoformat()}T{text}:00"


def build_xml(
    job: Job,
    *,
    program: str,
    arguments: str,
    daily_at: str = "12:30",
    start_when_available: bool = True,
    user_id: str = "",
) -> str:
    """生成 Task Scheduler XML：登录后 2 分钟 + 每日定时，错过的尽快补跑。"""
    user = escape(user_id or current_user())
    author = f"<Author>{user}</Author>" if user else ""
    working_dir = f"<WorkingDirectory>{escape(job.cwd)}</WorkingDirectory>" if job.cwd else ""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{escape(job.description or job.name)}</Description>
    {author}
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <UserId>{user}</UserId>
      <Enabled>true</Enabled>
      <Delay>PT2M</Delay>
    </LogonTrigger>
    <CalendarTrigger>
      <StartBoundary>{escape(start_boundary(daily_at))}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>{str(start_when_available).lower()}</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowHardTerminate>true</AllowHardTerminate>
    <ExecutionTimeLimit>PT{max(1, job.timeout_minutes)}M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(program)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      {working_dir}
    </Exec>
  </Actions>
</Task>
"""


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    flags = CREATE_NO_WINDOW if Path("C:/Windows").exists() else 0
    return subprocess.run(command, capture_output=True, text=True, creationflags=flags, check=False)


def install(job: Job, program: str, arguments: str, *, daily_at: str = "12:30") -> str:
    """注册计划任务，返回 schtasks 输出。"""
    xml = build_xml(job, program=program, arguments=arguments, daily_at=daily_at)
    with tempfile.NamedTemporaryFile("w", suffix=".xml", encoding="utf-16", delete=False) as handle:
        handle.write(xml)
        xml_path = handle.name
    try:
        result = _run(["schtasks", "/Create", "/TN", task_name(job.name), "/XML", xml_path, "/F"])
    finally:
        Path(xml_path).unlink(missing_ok=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"schtasks /Create 失败：{result.stderr.strip() or result.stdout.strip()}"
        )
    return result.stdout.strip()


def uninstall(name: str) -> str:
    result = _run(["schtasks", "/Delete", "/TN", task_name(name), "/F"])
    if result.returncode != 0:
        raise RuntimeError(
            f"schtasks /Delete 失败：{result.stderr.strip() or result.stdout.strip()}"
        )
    return result.stdout.strip()


def query(name: str) -> str:
    result = _run(["schtasks", "/Query", "/TN", task_name(name), "/FO", "LIST"])
    return result.stdout.strip() if result.returncode == 0 else ""
