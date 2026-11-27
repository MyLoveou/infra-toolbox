"""定时任务基础能力：间隔解析、状态、到期判定、执行、日志轮转与计划任务 XML。"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from infra.schedule import store, windtask
from infra.schedule.cli import main
from infra.schedule.models import Job, format_interval, parse_interval
from infra.schedule.runner import LOCKED_EXIT, TIMEOUT_EXIT, is_due, next_due, run_job


@pytest.fixture(autouse=True)
def schedule_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(store.ENV_ROOT, str(tmp_path / "schedule"))
    yield tmp_path


def make_job(**overrides) -> Job:
    data = {
        "name": "demo",
        "command": [sys.executable, "-c", "print('hi')"],
        "interval_hours": 240.0,
    }
    data.update(overrides)
    return Job(**data)


def test_parse_interval_units():
    assert parse_interval("30m") == pytest.approx(0.5)
    assert parse_interval("6h") == pytest.approx(6)
    assert parse_interval("10d") == pytest.approx(240)
    assert parse_interval("2w") == pytest.approx(336)
    assert parse_interval("10D") == pytest.approx(240)


@pytest.mark.parametrize("bad", ["10", "0d", "-1h", "1x", "", "d10"])
def test_parse_interval_rejects_bad_input(bad: str):
    with pytest.raises(ValueError):
        parse_interval(bad)


def test_format_interval_round_trip():
    assert format_interval(240) == "10d"
    assert format_interval(6) == "6h"
    assert format_interval(0.5) == "30m"


def test_job_round_trip():
    job = make_job(cwd="C:/work", timeout_minutes=30, env={"A": "1"}, description="d")
    again = Job.from_dict(job.to_dict())
    assert again == job


def test_job_requires_command_list():
    with pytest.raises(ValueError):
        Job.from_dict({"name": "x", "command": "echo hi", "interval_hours": 1})


def test_store_round_trip_and_remove():
    job = make_job()
    path = store.save_job(job)
    assert path.is_file()
    assert store.load_job("demo") == job
    assert [item.name for item in store.list_jobs()] == ["demo"]
    store.remove_job("demo")
    assert store.list_jobs() == []
    with pytest.raises(FileNotFoundError):
        store.load_job("demo")


def test_is_due_without_history_and_after_interval():
    assert is_due({}, 240) is True
    now = 1_000_000.0
    fresh = {"last_success": now - 3600}
    assert is_due(fresh, 240, now) is False
    stale = {"last_success": now - 241 * 3600}
    assert is_due(stale, 240, now) is True
    assert next_due(fresh, 240) == pytest.approx(now - 3600 + 240 * 3600)


def test_run_job_success_then_skipped():
    job = make_job()
    assert run_job(job) == 0
    state = store.read_state("demo")
    assert state["last_exit"] == 0
    assert state["runs"] == 1
    assert state["last_success"]

    assert run_job(job) == 0
    state = store.read_state("demo")
    assert state["runs"] == 1
    assert state["last_skipped"]
    assert "skip" in store.append_log("demo", "probe").read_text(encoding="utf-8")


def test_run_job_force_ignores_interval():
    job = make_job()
    assert run_job(job) == 0
    assert run_job(job, force=True) == 0
    assert store.read_state("demo")["runs"] == 2


def test_run_job_captures_failure_exit_code():
    job = make_job(command=[sys.executable, "-c", "import sys; sys.exit(3)"])
    assert run_job(job) == 3
    state = store.read_state("demo")
    assert state["last_exit"] == 3
    assert state["last_error"] == "exit 3"
    assert "last_success" not in state or state["last_success"] is None


def test_run_job_timeout():
    job = make_job(
        command=[sys.executable, "-c", "import time; time.sleep(5)"], timeout_minutes=0.02
    )
    assert run_job(job) == TIMEOUT_EXIT
    assert store.read_state("demo")["last_exit"] == TIMEOUT_EXIT


def test_run_job_respects_running_lock():
    store.save_job(make_job())
    lock = store.acquire_lock("demo")
    assert lock is not None
    try:
        assert run_job(store.load_job("demo")) == LOCKED_EXIT
        assert store.read_state("demo")["last_locked"]
    finally:
        store.release_lock(lock)


def test_append_log_rotates():
    store.append_log("demo", "x" * 100)
    path = store.log_path("demo")
    big = 3 * 1024 * 1024
    path.write_text("y" * big, encoding="utf-8")
    store.append_log("demo", "after")
    assert path.with_suffix(".log.1").is_file()
    assert "after" in path.read_text(encoding="utf-8")


def test_build_xml_contains_triggers_and_escapes():
    job = make_job(name="site", description="备份 & 校验")
    xml = windtask.build_xml(
        job,
        program="pythonw.exe",
        arguments='-m infra.schedule run --name "site"',
        user_id="PC\\tester",
    )
    assert "<LogonTrigger>" in xml and "<CalendarTrigger>" in xml
    assert "<StartWhenAvailable>true</StartWhenAvailable>" in xml
    assert "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>" in xml
    assert "<ExecutionTimeLimit>PT120M</ExecutionTimeLimit>" in xml
    assert "备份 &amp; 校验" in xml
    assert "<UserId>PC\\tester</UserId>" in xml


def test_logon_trigger_is_bound_to_user():
    """登录触发必须带 UserId：否则等于"任何用户登录都跑"，注册需要管理员权限。"""
    job = make_job(name="site")
    xml = windtask.build_xml(job, program="a.exe", arguments="x", user_id="PC\\tester")
    trigger = xml[xml.index("<LogonTrigger>") : xml.index("</LogonTrigger>")]
    assert "<UserId>PC\\tester</UserId>" in trigger
    principal = xml[xml.index('<Principal id="Author">') : xml.index("</Principal>")]
    assert "<UserId>PC\\tester</UserId>" in principal


def test_start_boundary_expands_clock_time():
    from datetime import date

    assert windtask.start_boundary("03:15", today=date(2026, 11, 28)) == "2026-11-28T03:15:00"
    assert windtask.start_boundary("2026-11-28T03:15:00") == "2026-11-28T03:15:00"


def test_current_user_uses_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("USERDOMAIN", "PC")
    monkeypatch.setenv("USERNAME", "tester")
    assert windtask.current_user() == "PC\\tester"


def test_install_builds_schtasks_command(monkeypatch: pytest.MonkeyPatch):
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "SUCCESS", "")

    monkeypatch.setattr(windtask.subprocess, "run", fake_run)
    output = windtask.install(make_job(), "pythonw.exe", "-m infra.schedule run --name demo")
    assert output == "SUCCESS"
    command = calls[0]
    assert command[0] == "schtasks"
    assert command[1] == "/Create"
    assert "/XML" in command
    assert command[command.index("/TN") + 1] == "infra\\demo"


def test_install_raises_on_failure(monkeypatch: pytest.MonkeyPatch):
    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, "", "拒绝访问")

    monkeypatch.setattr(windtask.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="拒绝访问"):
        windtask.install(make_job(), "pythonw.exe", "-m x")


def test_cli_add_list_status_json(capsys: pytest.CaptureFixture[str]):
    code = main(["add", "--name", "site", "--every", "10d", "--command", 'python -c "print(1)"'])
    assert code == 0
    capsys.readouterr()

    assert main(["list", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["name"] == "site"
    assert rows[0]["interval"] == "10d"
    assert rows[0]["due_now"] is True

    assert main(["status", "--name", "site", "--json"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["log"].endswith("site.log")


def test_cli_add_rejects_bad_interval(capsys: pytest.CaptureFixture[str]):
    assert main(["add", "--name", "x", "--every", "10", "--command", "echo"]) == 2
    assert "间隔格式不支持" in capsys.readouterr().err


def test_cli_unknown_job_returns_2(capsys: pytest.CaptureFixture[str]):
    assert main(["status", "--name", "missing"]) == 2
    assert "任务不存在" in capsys.readouterr().err


def test_state_time_helpers():
    stamp = time.time()
    from infra.schedule.cli import _iso

    assert _iso(stamp).startswith(time.strftime("%Y-%m", time.localtime(stamp)))
    assert _iso(None) == "—"
