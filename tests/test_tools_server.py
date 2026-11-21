from __future__ import annotations

import json
import platform
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from infra.tools import logs
from infra.tools.manifest import load_manifest
from infra.tools.platforms import normalize_platform
from infra.tools.server import Server, Session, build_handler

CURRENT = normalize_platform(platform.system(), platform.machine())
TOKEN = "test-token"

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
port = 6399
health = "http://127.0.0.1:6399/health"
ui_url = "http://127.0.0.1:6399/"
"""


@contextmanager
def running_server(
    tmp_path: Path,
    opened: list[str] | None = None,
    manifest_text: str = MANIFEST,
) -> Iterator[tuple[str, Session]]:
    path = tmp_path / "tools.toml"
    path.write_text(manifest_text.format(platform=CURRENT), encoding="utf-8")
    manifest = load_manifest(path)
    session = Session(
        manifest=manifest,
        token=TOKEN,
        opener=(opened.append if opened is not None else (lambda url: None)),
    )
    server = Server(("127.0.0.1", 0), build_handler(session))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", session
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def _get(url: str, token: str | None = TOKEN) -> tuple[int, dict]:
    request = urllib.request.Request(url)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


def _post(url: str, token: str | None = TOKEN) -> tuple[int, dict]:
    request = urllib.request.Request(url, data=b"", method="POST")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


def test_health_is_open(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, _):
        status, body = _get(f"{base}/health", token=None)
    assert status == 200
    assert body["status"] == "ok"


def test_api_requires_token(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, _):
        status, body = _get(f"{base}/api/tools", token=None)
    assert status == 401
    assert body["error"]["code"] == "unauthorized"


def test_wrong_token_is_rejected(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, _):
        status, _ = _get(f"{base}/api/tools", token="nope")
    assert status == 401


def test_tools_snapshot(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, _):
        status, body = _get(f"{base}/api/tools")
    assert status == 200
    [tool] = body["tools"]
    assert tool["id"] == "demo"
    assert tool["run"]["running"] is False


def test_unknown_tool_is_404(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, _):
        status, body = _get(f"{base}/api/tools/ghost/logs")
    assert status == 404
    assert body["error"]["code"] == "unknown_tool"


def test_stop_on_idle_tool_reports_false(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, _):
        status, body = _post(f"{base}/api/tools/demo/stop")
    assert status == 200
    assert body["stopped"] is False


def test_start_without_install_is_rejected(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, _):
        status, body = _post(f"{base}/api/tools/demo/start")
    assert status == 400
    assert body["error"]["code"] == "tool_error"


def test_logs_incremental(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, session):
        path = logs.log_path(session.manifest, session.manifest.tools[0])
        logs.append(path, "line one\n")

        status, body = _get(f"{base}/api/tools/demo/logs?offset=0")
        assert status == 200
        assert body["lines"] == ["line one"]
        offset = body["next_offset"]

        logs.append(path, "line two\n")
        status, body = _get(f"{base}/api/tools/demo/logs?offset={offset}")
        assert body["lines"] == ["line two"]


def test_logs_can_be_cleared(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, session):
        path = logs.log_path(session.manifest, session.manifest.tools[0])
        logs.append(path, "noise\n")

        status, body = _post(f"{base}/api/tools/demo/logs/clear")
        assert status == 200
        assert body["cleared"] is True
        assert path.read_text(encoding="utf-8") == ""


def test_open_reports_not_ready(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, _):
        status, body = _post(f"{base}/api/tools/demo/open")
    assert status == 409
    assert body["error"]["code"] == "not_ready"


def test_open_without_address(tmp_path: Path) -> None:
    manifest = MANIFEST.replace('ui_url = "http://127.0.0.1:6399/"', "")
    with running_server(tmp_path, manifest_text=manifest) as (base, _):
        status, body = _post(f"{base}/api/tools/demo/open")
    assert status == 400
    assert body["error"]["code"] == "no_address"


def test_open_when_ready_uses_opener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    with running_server(tmp_path, opened) as (base, _):
        from infra.tools import server as server_module

        monkeypatch.setattr(server_module, "port_open", lambda port: True)

        status, body = _post(f"{base}/api/tools/demo/open")

    assert status == 200
    assert body == {"opened": True, "url": "http://127.0.0.1:6399/"}
    assert opened == ["http://127.0.0.1:6399/"]


def test_reveal_reports_not_installed(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, _):
        status, body = _post(f"{base}/api/tools/demo/reveal")
    assert status == 409
    assert body["error"]["code"] == "not_installed"


def test_reveal_calls_revealer(tmp_path: Path) -> None:
    revealed: list[str] = []
    with running_server(tmp_path) as (base, session):
        session.revealer = revealed.append
        from infra.tools.layout import installation_dir

        target = installation_dir(session.manifest, session.manifest.tools[0])
        target.mkdir(parents=True)
        (target / "demo.exe").write_text("", encoding="utf-8")

        status, body = _post(f"{base}/api/tools/demo/reveal")

    assert status == 200
    assert body["revealed"] is True
    assert revealed == [str(target)]


def test_snapshot_includes_endpoint(tmp_path: Path) -> None:
    with running_server(tmp_path) as (base, _):
        status, body = _get(f"{base}/api/tools")
    assert status == 200
    assert body["tools"][0]["endpoint"] == {
        "url": "http://127.0.0.1:6399/",
        "ready": False,
        "kind": "web",
    }


def test_opener_runs_when_service_becomes_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    with running_server(tmp_path, opened) as (base, session):
        from infra.tools import server as server_module

        monkeypatch.setattr(server_module, "wait_ready", lambda url, timeout=30.0: True)
        session.manifest.tools[0]

        from infra.tools.layout import installation_dir

        target = installation_dir(session.manifest, session.manifest.tools[0])
        target.mkdir(parents=True)
        (target / "demo.exe").write_text("", encoding="utf-8")

        def fake_launch(manifest, tool, platform_name, supervise=False):
            from infra.tools.process import RunState

            return RunState(tool=tool.id, pid=1, started_at="", exe="demo.exe")

        monkeypatch.setattr(server_module, "launch", fake_launch)

        status, body = _post(f"{base}/api/tools/demo/start")
        assert status == 202
        assert body["pid"] == 1

        for _ in range(50):
            if opened:
                break
            threading.Event().wait(0.05)

    assert opened == ["http://127.0.0.1:6399/"]
