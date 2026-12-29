"""Nginx 参考应用器：校验、备份、原子写、reload 与回滚。"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Protocol

from infra.netguard.config import SERVICE_RE, TargetConfig
from infra.netguard.errors import ApplyError
from infra.netguard.model import (
    AppliedFile,
    ApplyRecord,
    RenderedArtifact,
    RuleSet,
    utc_now_iso,
)
from infra.netguard.store import Store, atomic_write_bytes

Runner = Callable[..., subprocess.CompletedProcess[str]]


class Applier(Protocol):
    """目标应用器协议：负责写入、校验和回滚。"""

    def apply(
        self,
        rules: RuleSet,
        artifact: RenderedArtifact,
        target: TargetConfig,
        *,
        source_digests: Mapping[str, str] | None = None,
    ) -> ApplyRecord:
        """应用规则并返回记录。"""
        ...

    def rollback(self, target: TargetConfig) -> None:
        """恢复上一次成功应用前的产物。"""
        ...


def _tail(text: str, limit: int = 2000) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[-limit:]


class NginxApplier:
    """Nginx 的 systemd 服务器实现；`nginx_bin` 固定按 PATH 查找。"""

    def __init__(
        self,
        store: Store,
        *,
        runner: Runner | None = None,
        nginx_bin: str = "nginx",
        clock: Callable[[], str] = utc_now_iso,
    ) -> None:
        self._store = store
        self._runner: Runner = runner or subprocess.run
        self._nginx_bin = nginx_bin
        self._clock = clock

    def _run(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        try:
            return self._runner(
                command,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as exc:
            raise ApplyError(f"无法执行命令 {command[0]}：{exc}") from exc

    def _validate(self) -> None:
        result = self._run([self._nginx_bin, "-t"])
        if result.returncode != 0:
            detail = _tail(result.stderr or result.stdout or "nginx -t 返回非零")
            raise ApplyError(f"nginx -t 校验失败：{detail}")

    def _reload(self, service: str) -> None:
        if not SERVICE_RE.match(service):
            raise ApplyError(f"Nginx 服务名无效：{service!r}")
        result = self._run(["systemctl", "reload", service])
        if result.returncode != 0:
            detail = _tail(result.stderr or result.stdout or "systemctl reload 返回非零")
            raise ApplyError(f"Nginx reload 失败：{detail}")

    def _check_target(self, target: TargetConfig) -> None:
        if target.kind != "nginx":
            raise ApplyError(f"不支持的 Nginx 目标类型：{target.kind}")
        if not SERVICE_RE.match(target.service):
            raise ApplyError(f"Nginx 服务名无效：{target.service!r}")

    def _paths(
        self, artifact: RenderedArtifact, target: TargetConfig
    ) -> list[tuple[str, Path, str]]:
        """把产物文件名映射到目标路径，并做安全校验。"""
        if target.name != artifact.target:
            raise ApplyError(f"产物目标 {artifact.target!r} 与配置目标 {target.name!r} 不一致")
        if artifact.metadata.get("response") not in (None, target.response):
            raise ApplyError("产物响应码与目标配置不一致")
        by_name = {item.name: item.content for item in artifact.files}
        if target.response == 403:
            if set(by_name) != {"deny"} or not target.output:
                raise ApplyError("403 目标需要单个 deny 产物和 output 路径")
            pairs = [("deny", Path(target.output), by_name["deny"])]
        elif target.response == 451:
            if set(by_name) != {"geo", "return"} or not target.http_output or not target.server_output:
                raise ApplyError("451 目标需要 geo/return 产物和 http_output/server_output 路径")
            pairs = [
                ("geo", Path(target.http_output), by_name["geo"]),
                ("return", Path(target.server_output), by_name["return"]),
            ]
        else:
            raise ApplyError(f"不支持的 Nginx 响应码：{target.response}")
        for _, path, _ in pairs:
            if not path.is_absolute():
                raise ApplyError(f"目标路径必须是绝对路径：{path}")
            if not path.parent.is_dir():
                raise ApplyError(f"目标目录不存在：{path.parent}")
            if path.is_symlink():
                raise ApplyError(f"拒绝写入符号链接：{path}")
            if path.exists() and not path.is_file():
                raise ApplyError(f"目标路径不是普通文件：{path}")
        return pairs

    def _all_match(self, pairs: list[tuple[str, Path, str]]) -> bool:
        for _, path, content in pairs:
            if not path.is_file() or path.is_symlink():
                return False
            try:
                if path.read_bytes() != content.encode("utf-8"):
                    return False
            except OSError:
                return False
        return True

    def _backup(
        self, target_name: str, pairs: list[tuple[str, Path, str]]
    ) -> tuple[Path, list[AppliedFile]]:
        backup_dir = self._store.make_backup_dir(target_name)
        computed: list[AppliedFile] = []
        try:
            for index, (name, path, _) in enumerate(pairs):
                if path.exists():
                    backup_path = backup_dir / f"{index:02d}.bak"
                    atomic_write_bytes(backup_path, path.read_bytes(), mode=0o600)
                    computed.append(
                        AppliedFile(
                            name=name,
                            path=str(path),
                            existed=True,
                            backup=str(backup_path),
                        )
                    )
                else:
                    computed.append(
                        AppliedFile(name=name, path=str(path), existed=False, backup=None)
                    )
        except OSError as exc:
            self._store.remove_backup_dir(backup_dir)
            raise ApplyError(f"备份旧产物失败：{exc}") from exc
        return backup_dir, computed

    def _restore(self, files: list[AppliedFile]) -> None:
        for item in files:
            path = Path(item.path)
            if item.existed:
                if not item.backup:
                    raise ApplyError(f"备份记录缺少备份文件：{item.path}")
                backup = Path(item.backup)
                if not backup.is_file():
                    raise ApplyError(f"备份文件不存在：{backup}")
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_bytes(path, backup.read_bytes(), mode=0o644)
            elif path.exists() or path.is_symlink():
                path.unlink()

    def apply(
        self,
        rules: RuleSet,
        artifact: RenderedArtifact,
        target: TargetConfig,
        *,
        source_digests: Mapping[str, str] | None = None,
    ) -> ApplyRecord:
        with self._store.lock():
            self._check_target(target)
            pairs = self._paths(artifact, target)
            previous = self._store.load_record(target.name)
            if (
                previous is not None
                and previous.artifact_digest == artifact.digest
                and self._all_match(pairs)
            ):
                return previous
            backup_dir: Path | None = None
            applied: list[AppliedFile] = []
            reloaded = False
            try:
                backup_dir, applied = self._backup(target.name, pairs)
                for _, path, content in pairs:
                    atomic_write_bytes(path, content.encode("utf-8"), mode=0o644)
                self._validate()
                self._reload(target.service)
                reloaded = True
                record = ApplyRecord(
                    target=target.name,
                    policy=artifact.policy,
                    artifact_digest=artifact.digest,
                    blocked=tuple(rules.block.to_list()),
                    allowed=tuple(rules.allow.to_list()),
                    sources=dict(source_digests or {}),
                    applied_at=self._clock(),
                    backup_dir=str(backup_dir),
                    files=tuple(applied),
                )
                self._store.save_record(record)
            except BaseException as exc:
                restore_error: Exception | None = None
                try:
                    self._restore(applied)
                except Exception as restore_exc:
                    restore_error = restore_exc
                if restore_error is None and reloaded:
                    with suppress(Exception):
                        self._validate()
                        self._reload(target.service)
                if restore_error is None and backup_dir is not None:
                    with suppress(Exception):
                        self._store.remove_backup_dir(backup_dir)
                if restore_error is not None:
                    raise ApplyError(
                        f"应用失败且恢复旧产物失败：{restore_error}；原错误：{exc}"
                    ) from exc
                if isinstance(exc, ApplyError):
                    raise
                raise ApplyError(f"应用失败：{exc}") from exc
            if previous is not None and backup_dir is not None:
                old_backup = previous.backup_dir
                if old_backup != str(backup_dir):
                    with suppress(Exception):
                        self._store.remove_backup_dir(old_backup)
            return record

    def rollback(self, target: TargetConfig) -> None:
        with self._store.lock():
            self._check_target(target)
            record = self._store.load_record(target.name)
            if record is None:
                raise ApplyError(f"目标 {target.name} 没有可回滚的应用记录")
            for item in record.files:
                path = Path(item.path)
                if path.parent.is_dir() is False:
                    raise ApplyError(f"回滚目标目录不存在：{path.parent}")
                if path.is_symlink():
                    raise ApplyError(f"拒绝写入符号链接：{path}")
                if path.exists() and not path.is_file():
                    raise ApplyError(f"回滚目标不是普通文件：{path}")
                if item.existed and (not item.backup or not Path(item.backup).is_file()):
                    raise ApplyError(f"回滚备份缺失：{item.path}")
            self._restore(list(record.files))
            self._validate()
            self._reload(target.service)
            self._store.clear_record(target.name)
            self._store.remove_backup_dir(record.backup_dir)
