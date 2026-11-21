from __future__ import annotations

import hashlib
import io
import os
import platform
import zipfile
from pathlib import Path

import pytest

from infra.tools import install as install_module
from infra.tools.errors import InfraToolsError
from infra.tools.install import install_tool, sha256_of
from infra.tools.manifest import load_manifest
from infra.tools.platforms import normalize_platform
from infra.tools.process import is_alive

CURRENT = normalize_platform(platform.system(), platform.machine())

MANIFEST = """
schema_version = 1
tools_root = "tools"

[[tool]]
id = "demo"
title = "Demo"
kind = "desktop-gui"
status = "active"
version = "1.0.0"
license = "MIT"
redistribute = false

[[tool.artifact]]
platform = "{platform}"
url = "https://example.com/demo.zip"
archive = "zip"
size = {size}
sha256 = "{sha}"
exe = "demo.exe"
"""


def _payload() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("demo.exe", b"binary")
        bundle.writestr("data/readme.txt", b"hi")
    return buffer.getvalue()


def _manifest(tmp_path: Path, payload: bytes) -> Path:
    path = tmp_path / "tools.toml"
    path.write_text(
        MANIFEST.format(
            platform=CURRENT,
            size=len(payload),
            sha=hashlib.sha256(payload).hexdigest(),
        ),
        encoding="utf-8",
    )
    return path


def _patch_download(monkeypatch: pytest.MonkeyPatch, payload: bytes) -> None:
    def fake_download(url: str, destination: Path, expected_size: int = 0, on_progress=None):
        destination.write_bytes(payload)
        if on_progress:
            on_progress("download", len(payload), len(payload))
        return destination

    monkeypatch.setattr(install_module, "download", fake_download)


def test_install_extracts_and_places_version_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _payload()
    manifest = load_manifest(_manifest(tmp_path, payload))
    _patch_download(monkeypatch, payload)

    target = install_tool(manifest, manifest.tools[0], CURRENT)

    assert target == (tmp_path / "tools" / "demo" / "1.0.0").resolve()
    assert (target / "demo.exe").is_file()
    assert (target / "data" / "readme.txt").is_file()
    assert not list(target.parent.glob(".staging-*"))


def test_install_rejects_checksum_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _payload()
    manifest = load_manifest(_manifest(tmp_path, payload))
    _patch_download(monkeypatch, payload + b"tampered")

    with pytest.raises(InfraToolsError, match="sha256 mismatch"):
        install_tool(manifest, manifest.tools[0], CURRENT)

    assert not (tmp_path / "tools" / "demo" / "1.0.0").exists()
    assert not list((tmp_path / "tools" / "demo").glob(".staging-*"))


def test_install_refuses_unpinned_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _payload()
    path = _manifest(tmp_path, payload)
    text = path.read_text(encoding="utf-8")
    sha = hashlib.sha256(payload).hexdigest()
    path.write_text(text.replace(sha, ""), encoding="utf-8")
    manifest = load_manifest(path)

    with pytest.raises(InfraToolsError, match="no pinned sha256"):
        install_tool(manifest, manifest.tools[0], CURRENT)


def test_install_refuses_planned_tool(tmp_path: Path) -> None:
    path = _manifest(tmp_path, _payload())
    text = path.read_text(encoding="utf-8").replace('status = "active"', 'status = "planned"')
    path.write_text(text, encoding="utf-8")
    manifest = load_manifest(path)

    with pytest.raises(InfraToolsError, match="install unavailable"):
        install_tool(manifest, manifest.tools[0], CURRENT)


def test_install_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _payload()
    manifest = load_manifest(_manifest(tmp_path, payload))
    calls = {"count": 0}

    def counting_download(url, destination, expected_size=0, on_progress=None):
        calls["count"] += 1
        destination.write_bytes(payload)
        return destination

    monkeypatch.setattr(install_module, "download", counting_download)

    install_tool(manifest, manifest.tools[0], CURRENT)
    install_tool(manifest, manifest.tools[0], CURRENT)

    assert calls["count"] == 1


def test_zip_traversal_is_rejected(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("../escape.txt", b"nope")
    archive = tmp_path / "bad.zip"
    archive.write_bytes(buffer.getvalue())

    with pytest.raises(InfraToolsError, match="unsafe archive member"):
        install_module.extract(archive, tmp_path / "out", "zip")


def test_sha256_of_matches_hashlib(tmp_path: Path) -> None:
    path = tmp_path / "file.bin"
    path.write_bytes(b"infra")
    assert sha256_of(path) == hashlib.sha256(b"infra").hexdigest()


def test_is_alive_recognises_current_process() -> None:
    assert is_alive(os.getpid())
    assert not is_alive(999_999_999)
