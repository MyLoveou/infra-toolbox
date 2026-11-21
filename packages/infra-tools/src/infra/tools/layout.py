"""安装目录布局：<tools_root>/<id>/<version>/。

版本是目录的第一段，因此同一工具的多个版本可以并存；可执行文件按 artifact.exe
在版本目录下递归定位，不假设压缩包内部的层级。
"""

from __future__ import annotations

from pathlib import Path

from .manifest import Manifest
from .models import Tool


def installation_dir(manifest: Manifest, tool: Tool) -> Path:
    """该工具当前版本的目标目录。"""
    return manifest.tools_root / tool.id / (tool.version or "unversioned")


def find_executable(manifest: Manifest, tool: Tool, platform_name: str) -> Path | None:
    """在版本目录下定位可执行文件；未安装或清单缺 exe 时返回 None。"""
    artifact = tool.artifact_for(platform_name)
    if artifact is None or not artifact.exe:
        return None
    base = installation_dir(manifest, tool)
    if not base.is_dir():
        return None

    direct = base / artifact.exe
    if direct.is_file():
        return direct

    matches = [path for path in base.rglob(artifact.exe) if path.is_file()]
    if not matches:
        return None
    matches.sort(key=lambda path: (len(path.relative_to(base).parts), str(path)))
    return matches[0]


def is_installed(manifest: Manifest, tool: Tool, platform_name: str) -> bool:
    """判断工具是否已落到版本目录：有 exe 看 exe，无 exe 只看目录。"""
    artifact = tool.artifact_for(platform_name)
    if artifact is None or not artifact.exe:
        return installation_dir(manifest, tool).is_dir()
    return find_executable(manifest, tool, platform_name) is not None
