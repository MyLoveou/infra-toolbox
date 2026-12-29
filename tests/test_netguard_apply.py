"""netguard Nginx 应用器：备份、校验、失败恢复、回滚与锁。"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from infra.netguard.applier import NginxApplier
from infra.netguard.config import TargetConfig
from infra.netguard.errors import ApplyError, BusyError
from infra.netguard.model import RenderedArtifact, RuleSet
from infra.netguard.renderers import get_renderer
from infra.netguard.store import Store


def _runner(
    calls: list[list[str]], *, validate_code: int = 0, reload_code: int = 0
) -> Any:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(command))
        if command[0] == "nginx":
            if validate_code == 0:
                return subprocess.CompletedProcess(command, 0, "ok\n", "")
            return subprocess.CompletedProcess(command, validate_code, "", "invalid nginx config\n")
        if command[0] == "systemctl":
            if reload_code == 0:
                return subprocess.CompletedProcess(command, 0, "", "")
            return subprocess.CompletedProcess(command, reload_code, "", "reload failed\n")
        raise AssertionError(f"unexpected command: {command}")

    return run


def _setup(tmp_path: Path, response: int = 403):
    output = tmp_path / "out"
    output.mkdir()
    store = Store(tmp_path / "home")
    rules = RuleSet.from_cidrs(
        block=["198.51.100.0/24", "2001:db8::/32"],
        allow=["198.51.100.7/32"],
        sources=["s"],
    )
    if response == 403:
        target = TargetConfig(
            name="t",
            kind="nginx",
            response=403,
            output=str(output / "deny.conf"),
        )
    else:
        target = TargetConfig(
            name="t",
            kind="nginx",
            response=451,
            http_output=str(output / "geo.conf"),
            server_output=str(output / "return.inc"),
        )
    artifact = get_renderer("nginx").render(
        rules, policy="demo", target="t", options={"response": response}
    )
    return store, target, rules, artifact, output


def _apply(applier: NginxApplier, rules: RuleSet, artifact: RenderedArtifact, target: TargetConfig):
    return applier.apply(rules, artifact, target, source_digests={"s": "snapshot-digest"})


def test_apply_success_idempotent_and_rollback_removes_new_file(tmp_path: Path):
    store, target, rules, artifact, output = _setup(tmp_path)
    calls: list[list[str]] = []
    applier = NginxApplier(store, runner=_runner(calls), clock=lambda: "2026-01-01T00:00:00Z")

    record = _apply(applier, rules, artifact, target)

    target_file = output / "deny.conf"
    assert target_file.read_text(encoding="utf-8") == artifact.files[0].content
    assert calls == [["nginx", "-t"], ["systemctl", "reload", "nginx"]]
    assert record.target == "t"
    assert record.policy == "demo"
    assert record.artifact_digest == artifact.digest
    assert record.blocked == tuple(rules.block.to_list())
    assert record.allowed == ("198.51.100.7/32",)
    assert record.sources == {"s": "snapshot-digest"}
    assert record.files[0].existed is False
    assert store.load_record("t") == record

    again = _apply(applier, rules, artifact, target)
    assert again == record
    assert len(calls) == 2

    applier.rollback(target)
    assert not target_file.exists()
    assert store.load_record("t") is None
    assert len(calls) == 4
    with pytest.raises(ApplyError):
        applier.rollback(target)


def test_apply_replaces_existing_file_and_rollback_restores(tmp_path: Path):
    store, target, rules, artifact, output = _setup(tmp_path)
    target_file = output / "deny.conf"
    target_file.write_text("old nginx content\n", encoding="utf-8")
    calls: list[list[str]] = []
    applier = NginxApplier(store, runner=_runner(calls))

    record = _apply(applier, rules, artifact, target)

    assert target_file.read_text(encoding="utf-8") == artifact.files[0].content
    assert record.files[0].existed is True
    assert record.files[0].backup is not None
    assert Path(record.files[0].backup).is_file()
    assert Path(record.backup_dir).is_dir()

    applier.rollback(target)

    assert target_file.read_text(encoding="utf-8") == "old nginx content\n"
    assert store.load_record("t") is None
    assert not Path(record.backup_dir).exists()
    assert calls == [
        ["nginx", "-t"],
        ["systemctl", "reload", "nginx"],
        ["nginx", "-t"],
        ["systemctl", "reload", "nginx"],
    ]


@pytest.mark.parametrize("existed", [True, False])
def test_validation_failure_restores_and_cleans_up(tmp_path: Path, existed: bool):
    store, target, rules, artifact, output = _setup(tmp_path)
    target_file = output / "deny.conf"
    if existed:
        target_file.write_text("old nginx content\n", encoding="utf-8")
    calls: list[list[str]] = []
    applier = NginxApplier(store, runner=_runner(calls, validate_code=1))

    with pytest.raises(ApplyError, match="nginx -t"):
        _apply(applier, rules, artifact, target)

    if existed:
        assert target_file.read_text(encoding="utf-8") == "old nginx content\n"
    else:
        assert not target_file.exists()
    assert calls == [["nginx", "-t"]]
    assert store.load_record("t") is None
    backup_root = store.home / "backups" / "t"
    assert not backup_root.exists() or not any(backup_root.iterdir())


def test_reload_failure_restores_and_cleans_up(tmp_path: Path):
    store, target, rules, artifact, output = _setup(tmp_path)
    target_file = output / "deny.conf"
    target_file.write_text("old nginx content\n", encoding="utf-8")
    calls: list[list[str]] = []
    applier = NginxApplier(store, runner=_runner(calls, reload_code=1))

    with pytest.raises(ApplyError, match="reload"):
        _apply(applier, rules, artifact, target)

    assert target_file.read_text(encoding="utf-8") == "old nginx content\n"
    assert calls == [["nginx", "-t"], ["systemctl", "reload", "nginx"]]
    assert store.load_record("t") is None
    backup_root = store.home / "backups" / "t"
    assert not backup_root.exists() or not any(backup_root.iterdir())


def test_451_applies_two_files_and_rolls_back(tmp_path: Path):
    store, target, rules, artifact, output = _setup(tmp_path, response=451)
    calls: list[list[str]] = []
    applier = NginxApplier(store, runner=_runner(calls))

    record = _apply(applier, rules, artifact, target)

    geo = output / "geo.conf"
    server = output / "return.inc"
    assert geo.read_text(encoding="utf-8") == artifact.files[0].content
    assert server.read_text(encoding="utf-8") == artifact.files[1].content
    assert [item.name for item in record.files] == ["geo", "return"]
    assert calls == [["nginx", "-t"], ["systemctl", "reload", "nginx"]]

    applier.rollback(target)

    assert not geo.exists()
    assert not server.exists()
    assert store.load_record("t") is None


def test_apply_with_locked_store_is_busy(tmp_path: Path):
    store, target, rules, artifact, output = _setup(tmp_path)
    applier = NginxApplier(store, runner=_runner([]))

    with store.lock(), pytest.raises(BusyError):
        _apply(applier, rules, artifact, target)

    assert not (output / "deny.conf").exists()


def test_apply_requires_existing_parent_and_never_creates_it(tmp_path: Path):
    store, target, rules, artifact, _output = _setup(tmp_path)
    missing = replace(target, output=str(tmp_path / "missing" / "deny.conf"))

    with pytest.raises(ApplyError, match="目标目录不存在"):
        _apply(
            applier=NginxApplier(store, runner=_runner([])),
            rules=rules,
            artifact=artifact,
            target=missing,
        )

    assert not (tmp_path / "missing").exists()


def test_changed_second_apply_prunes_previous_backup(tmp_path: Path):
    store, target, rules, artifact, _output = _setup(tmp_path)
    calls: list[list[str]] = []
    applier = NginxApplier(store, runner=_runner(calls), clock=lambda: "2026-01-01T00:00:00Z")
    first = _apply(applier, rules, artifact, target)
    later_rules = RuleSet.from_cidrs(block=["203.0.113.0/24"], sources=["s"])
    later_artifact = get_renderer("nginx").render(
        later_rules, policy="demo", target="t", options={"response": 403}
    )

    second = _apply(applier, later_rules, later_artifact, target)

    assert second.backup_dir != first.backup_dir
    assert not Path(first.backup_dir).exists()
    assert Path(second.backup_dir).exists()
