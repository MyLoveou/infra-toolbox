from __future__ import annotations

import platform
from pathlib import Path

from infra.tools.endpoint import endpoint_view
from infra.tools.manifest import load_manifest
from infra.tools.platforms import normalize_platform

CURRENT = normalize_platform(platform.system(), platform.machine())

MANIFEST = """
schema_version = 1
tools_root = "tools"

[[tool]]
id = "demo"
title = "Demo"
kind = "web-ui"
status = "active"
version = "1.0.0"
license = "MIT"
redistribute = false

[tool.service]
port = 8188
health = "http://127.0.0.1:8188/health"
{ui}
"""


def _tool(tmp_path: Path, ui_line: str = 'ui_url = "http://127.0.0.1:8188/"'):
    path = tmp_path / "tools.toml"
    path.write_text(
        MANIFEST.format(platform=CURRENT, ui=ui_line),
        encoding="utf-8",
    )
    return load_manifest(path).tools[0]


def test_endpoint_ready_when_service_listens(tmp_path: Path) -> None:
    view = endpoint_view(_tool(tmp_path), True)
    assert view == {"url": "http://127.0.0.1:8188/", "ready": True, "kind": "web"}


def test_endpoint_not_ready_keeps_url(tmp_path: Path) -> None:
    view = endpoint_view(_tool(tmp_path), False)
    assert view == {"url": "http://127.0.0.1:8188/", "ready": False, "kind": "web"}


def test_endpoint_none_without_ui_url(tmp_path: Path) -> None:
    view = endpoint_view(_tool(tmp_path, ui_line=""), False)
    assert view == {"url": "", "ready": False, "kind": "none"}
