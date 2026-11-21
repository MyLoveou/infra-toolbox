"""工具日志的写入、轮转与增量读取。

日志是用户唯一能看到"工具内部发生了什么"的通道，所以它必须落盘、必须能按字节
增量读、必须不会无限增长。轮转只看大小，读取只看 offset，两边都不解析语义。
"""

from __future__ import annotations

from pathlib import Path
from typing import IO

from .manifest import Manifest
from .models import Tool

LOG_DIR = "logs"
LAUNCHER_LOG = "launcher.log"
MAX_BYTES = 5 * 1024 * 1024
KEEP = 3
READ_BYTES = 64 * 1024


def log_dir(manifest: Manifest, tool: Tool) -> Path:
    return manifest.tools_root / tool.id / LOG_DIR


def log_path(manifest: Manifest, tool: Tool) -> Path:
    return log_dir(manifest, tool) / f"{tool.id}.log"


def launcher_log_path(manifest: Manifest) -> Path:
    return manifest.tools_root / LAUNCHER_LOG


def rotate(path: Path, max_bytes: int = MAX_BYTES, keep: int = KEEP) -> bool:
    """超过阈值就把 <name> 依次后移，最旧的一份丢弃。"""
    if not path.is_file() or path.stat().st_size < max_bytes:
        return False
    for index in range(keep - 1, 0, -1):
        source = path.with_name(f"{path.name}.{index}")
        target = path.with_name(f"{path.name}.{index + 1}")
        if source.exists():
            target.unlink(missing_ok=True)
            source.replace(target)
    first = path.with_name(f"{path.name}.1")
    first.unlink(missing_ok=True)
    path.replace(first)
    return True


def open_log(manifest: Manifest, tool: Tool) -> tuple[Path, IO[bytes]]:
    """准备好日志文件并返回可交给子进程的写句柄。"""
    path = log_path(manifest, tool)
    path.parent.mkdir(parents=True, exist_ok=True)
    rotate(path)
    return path, path.open("ab", buffering=0)


def append(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rotate(path)
    with path.open("ab") as handle:
        handle.write(text.encode("utf-8"))


def clear(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    path.touch()


def tail(
    path: Path,
    offset: int = 0,
    max_lines: int = 500,
    read_bytes: int = READ_BYTES,
) -> tuple[list[str], int]:
    """从 offset 起读一块，只返回完整行，并给出下一次的 offset。"""
    if not path.is_file():
        return [], 0

    size = path.stat().st_size
    if offset < 0 or offset > size:
        offset = 0

    with path.open("rb") as handle:
        handle.seek(offset)
        chunk = handle.read(read_bytes)

    if not chunk:
        return [], offset

    if chunk.endswith(b"\n"):
        consumed = chunk
    else:
        cut = chunk.rfind(b"\n")
        if cut == -1:
            return [], offset
        consumed = chunk[: cut + 1]

    lines = consumed.decode("utf-8", errors="replace").splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    return lines, offset + len(consumed)
