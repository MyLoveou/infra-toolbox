"""本地快照、应用记录、备份目录、文件锁与原子写。"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from infra.netguard.errors import ApplyError, BusyError, ConfigError, SourceError
from infra.netguard.model import ApplyRecord, SourceSnapshot

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
ENV_HOME = "INFRA_NETGUARD_HOME"


def resolve_home(explicit: str | Path | None = None) -> Path:
    """解析状态根目录；root 在服务器上默认使用 `/var/lib/infra-netguard`。"""
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get(ENV_HOME)
    if env:
        return Path(env).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "infra" / "netguard"
    geteuid = getattr(os, "geteuid", None)
    if callable(geteuid) and geteuid() == 0:
        return Path("/var/lib/infra-netguard")
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "state"
    return base / "infra-netguard"


def atomic_write_bytes(path: Path, data: bytes, *, mode: int = 0o644) -> None:
    """同目录临时文件 + os.replace，避免半写文件。"""
    if not path.parent.is_dir():
        raise OSError(f"父目录不存在：{path.parent}")
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, mode)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str, *, mode: int = 0o600) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), mode=mode)


def _json_text(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _safe_name(name: str, kind: str) -> str:
    if not NAME_RE.match(name):
        raise ConfigError(f"{kind} 名称无效：{name!r}")
    return name


class Store:
    """一个状态根目录下的所有持久化读写。"""

    def __init__(self, home: str | Path) -> None:
        self.home = Path(home).expanduser()
        self.snapshots_dir = self.home / "snapshots"
        self.targets_dir = self.home / "targets"
        self.backups_dir = self.home / "backups"
        self.lock_path = self.home / "apply.lock"

    def _snapshot_dir(self, source_id: str) -> Path:
        return self.snapshots_dir / _safe_name(source_id, "来源")

    def load_snapshot(self, source_id: str) -> SourceSnapshot | None:
        directory = self._snapshot_dir(source_id)
        pointer_path = directory / "current.json"
        if not pointer_path.is_file():
            return None
        try:
            pointer = json.loads(pointer_path.read_text(encoding="utf-8"))
            file_name = str(pointer["file"])
            if Path(file_name).name != file_name:
                raise SourceError("快照指针含非法文件名")
            snapshot_path = directory / file_name
            snapshot = SourceSnapshot.from_dict(
                json.loads(snapshot_path.read_text(encoding="utf-8"))
            )
        except SourceError:
            raise
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise SourceError(f"快照损坏：{source_id}：{exc}") from exc
        if snapshot.source_id != source_id:
            raise SourceError(f"快照来源不匹配：{source_id}")
        if pointer.get("content_sha256") != snapshot.content_sha256:
            raise SourceError(f"快照指针摘要不匹配：{source_id}")
        return snapshot

    def save_snapshot(self, snapshot: SourceSnapshot) -> bool:
        """保存快照；当前快照内容未变时不动指针，返回是否发生变化。"""
        directory = self._snapshot_dir(snapshot.source_id)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        current = self.load_snapshot(snapshot.source_id)
        if current is not None and current.content_sha256 == snapshot.content_sha256:
            return False
        snapshot_file = directory / f"{snapshot.content_sha256}.json"
        if not snapshot_file.exists():
            atomic_write_text(snapshot_file, _json_text(snapshot.to_dict()), mode=0o600)
        pointer = {
            "content_sha256": snapshot.content_sha256,
            "file": snapshot_file.name,
        }
        atomic_write_text(directory / "current.json", _json_text(pointer), mode=0o600)
        return True

    def list_snapshots(self) -> list[SourceSnapshot]:
        if not self.snapshots_dir.is_dir():
            return []
        snapshots: list[SourceSnapshot] = []
        for child in sorted(self.snapshots_dir.iterdir()):
            if not child.is_dir():
                continue
            snapshot = self.load_snapshot(child.name)
            if snapshot is not None:
                snapshots.append(snapshot)
        return snapshots

    def _record_path(self, target: str) -> Path:
        return self.targets_dir / f"{_safe_name(target, '目标')}.json"

    def load_record(self, target: str) -> ApplyRecord | None:
        path = self._record_path(target)
        if not path.is_file():
            return None
        try:
            record = ApplyRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except ApplyError:
            raise
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise ApplyError(f"应用记录损坏：{target}：{exc}") from exc
        if record.target != target:
            raise ApplyError(f"应用记录目标不匹配：{target}")
        return record

    def save_record(self, record: ApplyRecord) -> None:
        path = self._record_path(record.target)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic_write_text(path, _json_text(record.to_dict()), mode=0o600)

    def clear_record(self, target: str) -> None:
        path = self._record_path(target)
        if path.exists():
            path.unlink()

    def make_backup_dir(self, target: str) -> Path:
        target = _safe_name(target, "目标")
        parent = self.backups_dir / target
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        return Path(tempfile.mkdtemp(prefix=f"{stamp}-", dir=str(parent)))

    def remove_backup_dir(self, path: str | Path) -> None:
        candidate = Path(path).resolve()
        root = self.backups_dir.resolve()
        if candidate == root or not candidate.is_relative_to(root):
            raise ApplyError(f"拒绝删除状态目录之外的路径：{path}")
        if candidate.exists():
            shutil.rmtree(candidate)

    @contextmanager
    def lock(self) -> Iterator[None]:
        """非阻塞互斥文件锁；进程退出后 OS 自动释放。"""
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(self.lock_path, "a+b") as handle:
            acquired = False
            try:
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0, os.SEEK_END)
                    if handle.tell() == 0:
                        handle.write(b"\0")
                        handle.flush()
                    handle.seek(0)
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    except OSError as exc:
                        raise BusyError("另一个 apply / rollback 正在运行") from exc
                else:
                    import fcntl

                    try:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except OSError as exc:
                        raise BusyError("另一个 apply / rollback 正在运行") from exc
                acquired = True
                yield
            finally:
                if acquired:
                    if os.name == "nt":
                        import msvcrt

                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
