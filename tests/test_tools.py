from __future__ import annotations

import json
import platform
from pathlib import Path

import pytest

from infra.tools.cli import EXIT_MANIFEST, EXIT_OK, EXIT_RUNTIME, main
from infra.tools.errors import ManifestError
from infra.tools.manifest import find_manifest, load_manifest
from infra.tools.platforms import normalize_platform

CURRENT = normalize_platform(platform.system(), platform.machine())

HEADER = """
schema_version = 1
tools_root = ".tools"
"""

TOOL = """
[[tool]]
id = "demo"
title = "Demo Tool"
kind = "desktop-gui"
status = "active"
version = "1.2.3"
license = "MIT"
redistribute = false
homepage = "https://example.com/demo"
provides = ["tts.speech"]
consumed_by = ["infra-audio"]

[tool.service]
port = 8976
health = "http://127.0.0.1:8976/health"
api_base = "http://127.0.0.1:8976/v1"
requires_api_key = false

[[tool.artifact]]
platform = "{platform}"
url = "https://example.com/demo.zip"
archive = "zip"
size = 1024
sha256 = "{sha}"
exe = "demo.exe"
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "tools.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _sample(tmp_path: Path, sha: str = "a" * 64, platform_name: str = CURRENT) -> Path:
    return _write(tmp_path, HEADER + TOOL.format(sha=sha, platform=platform_name))


def test_load_manifest_reads_tool(tmp_path: Path) -> None:
    manifest = load_manifest(_sample(tmp_path))

    assert manifest.path == (tmp_path / "tools.toml").resolve()
    assert manifest.tools_root == (tmp_path / ".tools").resolve()
    [tool] = manifest.tools
    assert tool.id == "demo"
    assert tool.version == "1.2.3"
    assert tool.service.port == 8976
    assert tool.provides == ("tts.speech",)
    [artifact] = tool.artifacts
    assert artifact.platform == CURRENT
    assert tool.artifact_for(CURRENT) is artifact
    assert tool.artifact_for("plan9-x64") is None


def test_duplicate_ids_rejected(tmp_path: Path) -> None:
    text = HEADER + TOOL.format(sha="a" * 64, platform=CURRENT) * 2
    with pytest.raises(ManifestError, match="duplicate tool id: demo"):
        load_manifest(_write(tmp_path, text))


def test_missing_redistribute_rejected(tmp_path: Path) -> None:
    text = _sample(tmp_path).read_text(encoding="utf-8").replace("redistribute = false\n", "")
    with pytest.raises(ManifestError, match="redistribute is required"):
        load_manifest(_write(tmp_path, text))


def test_active_tool_requires_version(tmp_path: Path) -> None:
    text = _sample(tmp_path).read_text(encoding="utf-8").replace('version = "1.2.3"\n', "")
    with pytest.raises(ManifestError, match="version is required"):
        load_manifest(_write(tmp_path, text))


def test_sha256_must_be_lowercase_hex(tmp_path: Path) -> None:
    with pytest.raises(ManifestError, match="sha256 must be 64 lowercase hex"):
        load_manifest(_sample(tmp_path, sha="NOT-A-HASH"))


def test_url_must_use_https(tmp_path: Path) -> None:
    text = _sample(tmp_path).read_text(encoding="utf-8").replace(
        "https://example.com/demo.zip", "http://example.com/demo.zip"
    )
    with pytest.raises(ManifestError, match="url must use https"):
        load_manifest(_write(tmp_path, text))


def test_unknown_tool_raises(tmp_path: Path) -> None:
    manifest = load_manifest(_sample(tmp_path))
    with pytest.raises(ManifestError, match="unknown tool: nope"):
        manifest.tool("nope")


def test_normalize_platform() -> None:
    assert normalize_platform("Windows", "AMD64") == "windows-x64"
    assert normalize_platform("Darwin", "arm64") == "macos-arm64"
    assert normalize_platform("Linux", "aarch64") == "linux-arm64"
    assert normalize_platform("Linux", "riscv64") == "linux-riscv64"


def test_list_json_reports_declared_tools(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _sample(tmp_path)

    code = main(["list", "--json", "--manifest", str(path)])

    assert code == EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == "1.0"
    [tool] = payload["tools"]
    assert tool["id"] == "demo"
    assert tool["installed"] is False
    assert tool["install_dir"].endswith(str(Path("demo") / "1.2.3"))
    assert tool["executable"] is None


def test_which_fails_when_not_installed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _sample(tmp_path)

    code = main(["which", "demo", "--manifest", str(path)])

    assert code == EXIT_RUNTIME
    assert "is not installed" in capsys.readouterr().err


def test_which_finds_nested_executable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _sample(tmp_path)
    exe = tmp_path / ".tools" / "demo" / "1.2.3" / "app" / "demo.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")

    code = main(["which", "demo", "--manifest", str(path)])

    assert code == EXIT_OK
    assert capsys.readouterr().out.strip() == str(exe)


def test_doctor_flags_unpinned_sha256(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _sample(tmp_path, sha="")

    assert main(["doctor", "--manifest", str(path)]) == EXIT_OK
    assert "sha256 not pinned" in capsys.readouterr().out

    assert main(["doctor", "--strict", "--manifest", str(path)]) == EXIT_MANIFEST


def test_planned_tool_needs_no_artifact(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = (
        HEADER
        + TOOL.format(sha="", platform=CURRENT)
        .replace('status = "active"', 'status = "planned"')
        .replace('version = "1.2.3"\n', "")
    )
    path = _write(tmp_path, text)

    assert main(["doctor", "--manifest", str(path)]) == EXIT_OK
    assert "status is planned" in capsys.readouterr().out


def test_doctor_reports_missing_platform_artifact(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _sample(tmp_path, platform_name="plan9-x64")

    assert main(["doctor", "--manifest", str(path)]) == EXIT_MANIFEST
    assert "no artifact for" in capsys.readouterr().out


def test_invalid_manifest_returns_manifest_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "schema_version = 99\n")

    assert main(["list", "--manifest", str(path)]) == EXIT_MANIFEST
    assert "manifest error" in capsys.readouterr().err


def test_snapshot_is_the_shared_view(tmp_path: Path) -> None:
    from infra.tools.platforms import current_platform
    from infra.tools.state import snapshot

    data = snapshot(load_manifest(_sample(tmp_path)), current_platform())

    assert data["schema_version"] == "1.0"
    assert data["platform"] == CURRENT
    assert data["tools"][0]["id"] == "demo"
    assert data["tools"][0]["installed"] is False
    assert isinstance(data["tools"][0]["service_running"], bool)
    assert data["summary"] == {"errors": 0, "warnings": 1}
    assert data["findings"][0]["tool"] == "demo"


def test_page_points_at_state_api() -> None:
    from infra.tools.webui import PAGE

    assert "/api/state" in PAGE
    assert "infra · tools" in PAGE


def test_missing_manifest_is_reported(tmp_path: Path) -> None:
    with pytest.raises(ManifestError, match="no tools.toml found"):
        find_manifest(tmp_path)
