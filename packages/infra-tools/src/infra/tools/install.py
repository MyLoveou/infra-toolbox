"""工具的下载、校验与安装。

安装是一条要么完成、要么不留痕的路径：先落到 staging 目录，校验通过后再整体
替换版本目录；任何一步失败都只清理 staging，不碰已装好的版本。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
import urllib.request
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path

from .errors import InfraToolsError
from .layout import find_executable, installation_dir, is_installed
from .manifest import Manifest
from .models import Tool

ProgressCallback = Callable[[str, int, int], None]

CHUNK = 256 * 1024
USER_AGENT = "infra-tools/1.0"


def install_tool(
    manifest: Manifest,
    tool: Tool,
    platform_name: str,
    *,
    force: bool = False,
    on_progress: ProgressCallback | None = None,
) -> Path:
    """安装工具并返回版本目录；已安装时直接返回，除非 force。"""
    if tool.status != "active":
        raise InfraToolsError(f"{tool.id} is {tool.status}; install unavailable")

    artifact = tool.artifact_for(platform_name)
    if artifact is None:
        raise InfraToolsError(f"{tool.id} has no artifact for {platform_name}")
    if not artifact.sha256:
        raise InfraToolsError(f"{tool.id} has no pinned sha256; refusing to install")
    if not artifact.url:
        raise InfraToolsError(f"{tool.id} artifact has no url")

    target = installation_dir(manifest, tool)
    if not force and is_installed(manifest, tool, platform_name):
        _report(on_progress, "already installed", 0, 0)
        return target

    staging = target.parent / f".staging-{uuid.uuid4().hex[:8]}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)

    try:
        archive = staging / f"payload.{_suffix(artifact.archive)}"
        download(artifact.url, archive, artifact.size, on_progress)
        digest = sha256_of(archive)
        if digest != artifact.sha256:
            raise InfraToolsError(
                f"sha256 mismatch for {tool.id}: expected {artifact.sha256}, got {digest}"
            )
        _report(on_progress, "checksum ok", 0, 0)

        root = staging / "root"
        root.mkdir()
        extract(archive, root, artifact.archive)
        _report(on_progress, "extracted", 0, 0)

        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(root, target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    if artifact.exe and find_executable(manifest, tool, platform_name) is None:
        raise InfraToolsError(f"{tool.id} installed but {artifact.exe} was not found")
    return target


def download(
    url: str,
    destination: Path,
    expected_size: int = 0,
    on_progress: ProgressCallback | None = None,
) -> Path:
    """流式下载到 destination，同时推进进度回调。"""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response, destination.open("wb") as handle:
        total = expected_size or int(response.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = response.read(CHUNK)
            if not chunk:
                break
            handle.write(chunk)
            done += len(chunk)
            if on_progress:
                on_progress("download", done, total)
    if expected_size and destination.stat().st_size != expected_size:
        raise InfraToolsError(
            f"size mismatch: expected {expected_size}, got {destination.stat().st_size}"
        )
    return destination


def sha256_of(path: Path) -> str:
    """计算文件摘要。"""
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def extract(archive: Path, destination: Path, kind: str) -> None:
    """解压到 destination，拒绝任何越出目标目录的成员。"""
    if kind == "zip":
        _extract_zip(archive, destination)
    elif kind == "tar.gz":
        _extract_tar(archive, destination)
    elif kind == "none":
        shutil.copy2(archive, destination / archive.name)
    else:
        raise InfraToolsError(f"unsupported archive: {kind}")


def _extract_zip(archive: Path, destination: Path) -> None:
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            target = _safe_target(destination, info.filename)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, target.open("wb") as handle:
                shutil.copyfileobj(source, handle)


def _extract_tar(archive: Path, destination: Path) -> None:
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle.getmembers():
            target = _safe_target(destination, member.name)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = bundle.extractfile(member)
            if source is None:
                continue
            with source, target.open("wb") as handle:
                shutil.copyfileobj(source, handle)


def _safe_target(destination: Path, name: str) -> Path:
    """把归档成员映射到目标目录内，拦截绝对路径与 ../ 逃逸。"""
    cleaned = name.replace("\\", "/")
    if cleaned.startswith("/") or (len(cleaned) > 1 and cleaned[1] == ":"):
        raise InfraToolsError(f"unsafe archive member: {name}")
    parts = [part for part in cleaned.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise InfraToolsError(f"unsafe archive member: {name}")
    target = destination.joinpath(*parts).resolve()
    root = destination.resolve()
    if root != target and root not in target.parents:
        raise InfraToolsError(f"unsafe archive member: {name}")
    return target


def _suffix(kind: str) -> str:
    return "tar.gz" if kind == "tar.gz" else ("zip" if kind == "zip" else "bin")


def _report(
    on_progress: ProgressCallback | None,
    stage: str,
    done: int,
    total: int,
) -> None:
    if on_progress:
        on_progress(stage, done, total)
