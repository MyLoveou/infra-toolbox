from __future__ import annotations

import platform
from pathlib import Path

import pytest

from infra.tools import logs
from infra.tools.health import wait_ready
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
ui_url = "http://127.0.0.1:8188/"

[[tool.artifact]]
platform = "{platform}"
url = "https://example.com/demo.zip"
archive = "zip"
size = 1
sha256 = "{sha}"
exe = "demo.exe"
"""


def _manifest(tmp_path: Path) -> tuple[object, object]:
    path = tmp_path / "tools.toml"
    path.write_text(
        MANIFEST.format(platform=CURRENT, sha="a" * 64),
        encoding="utf-8",
    )
    manifest = load_manifest(path)
    return manifest, manifest.tools[0]


def test_tail_reads_only_complete_lines(tmp_path: Path) -> None:
    path = tmp_path / "demo.log"
    path.write_bytes(b"one\ntwo\npart")

    lines, offset = logs.tail(path, 0)

    assert lines == ["one", "two"]
    assert offset == len(b"one\ntwo\n")


def test_tail_is_incremental(tmp_path: Path) -> None:
    path = tmp_path / "demo.log"
    path.write_bytes(b"one\n")
    lines, offset = logs.tail(path, 0)
    assert lines == ["one"]

    with path.open("ab") as handle:
        handle.write(b"two\n")
    lines, offset = logs.tail(path, offset)
    assert lines == ["two"]
    assert offset == len(b"one\ntwo\n")


def test_tail_resets_when_file_shrank(tmp_path: Path) -> None:
    path = tmp_path / "demo.log"
    path.write_bytes(b"fresh\n")

    lines, offset = logs.tail(path, 999)

    assert lines == ["fresh"]
    assert offset == len(b"fresh\n")


def test_tail_missing_file(tmp_path: Path) -> None:
    lines, offset = logs.tail(tmp_path / "nope.log")
    assert lines == []
    assert offset == 0


def test_rotate_keeps_three_files(tmp_path: Path) -> None:
    path = tmp_path / "demo.log"
    for index in range(4):
        path.write_text(f"gen{index}\n", encoding="utf-8")
        logs.rotate(path, max_bytes=1, keep=3)

    remaining = sorted(p.name for p in tmp_path.glob("demo.log*"))
    assert remaining == ["demo.log.1", "demo.log.2", "demo.log.3"]


def test_clear_truncates(tmp_path: Path) -> None:
    path = tmp_path / "demo.log"
    path.write_text("data\n", encoding="utf-8")

    logs.clear(path)

    assert path.exists()
    assert path.read_text(encoding="utf-8") == ""


def test_open_log_creates_dir(tmp_path: Path) -> None:
    manifest, tool = _manifest(tmp_path)

    path, handle = logs.open_log(manifest, tool)
    try:
        handle.write(b"hello\n")
    finally:
        handle.close()

    assert path.parent.name == "logs"
    assert path.read_text(encoding="utf-8") == "hello\n"


def test_wait_ready_returns_true_when_probe_succeeds() -> None:
    calls = {"count": 0}

    def probe(url: str) -> bool:
        calls["count"] += 1
        return calls["count"] >= 2

    assert wait_ready("http://x/health", timeout=5, probe=probe, sleep=lambda _: None)
    assert calls["count"] == 2


def test_wait_ready_times_out() -> None:
    now = {"value": 0.0}

    def clock() -> float:
        return now["value"]

    def sleep(seconds: float) -> None:
        now["value"] += seconds

    assert not wait_ready(
        "http://x/health",
        timeout=1.0,
        interval=0.5,
        probe=lambda _: False,
        sleep=sleep,
        clock=clock,
    )


def test_wait_ready_backs_off_up_to_max() -> None:
    delays: list[float] = []
    state = {"now": 0.0}

    def sleep(seconds: float) -> None:
        delays.append(seconds)
        state["now"] += seconds

    wait_ready(
        "http://x/health",
        timeout=10.0,
        interval=0.5,
        max_interval=2.0,
        probe=lambda _: False,
        sleep=sleep,
        clock=lambda: state["now"],
    )

    assert delays[:4] == [0.5, 1.0, 2.0, 2.0]


def test_wait_ready_rejects_empty_url() -> None:
    assert not wait_ready("", timeout=1.0)


def test_manifest_accepts_loopback_ui_url(tmp_path: Path) -> None:
    _, tool = _manifest(tmp_path)
    assert tool.service.ui_url == "http://127.0.0.1:8188/"


def test_manifest_rejects_external_ui_url(tmp_path: Path) -> None:
    path = tmp_path / "tools.toml"
    text = MANIFEST.format(platform=CURRENT, sha="a" * 64).replace(
        'ui_url = "http://127.0.0.1:8188/"', 'ui_url = "https://evil.example.com/"'
    )
    path.write_text(text, encoding="utf-8")

    from infra.tools.errors import ManifestError

    with pytest.raises(ManifestError, match="ui_url must point at"):
        load_manifest(path)
