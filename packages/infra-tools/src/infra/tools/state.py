"""把清单与本机状态整理成稳定结构，供 CLI 与本地面板共用。"""

from __future__ import annotations

import socket
from typing import Any

from .endpoint import endpoint_view
from .layout import find_executable, installation_dir, is_installed
from .logs import log_path
from .manifest import Manifest
from .models import Tool

OUTPUT_SCHEMA = "1.0"


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.3) -> bool:
    """探测本机端口是否有服务在监听。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def tool_payload(manifest: Manifest, tool: Tool, platform_name: str) -> dict[str, Any]:
    """单个工具在当前平台上的完整状态。"""
    artifact = tool.artifact_for(platform_name)
    executable = find_executable(manifest, tool, platform_name)
    payload = tool.to_dict()
    payload["platform"] = platform_name
    payload["artifact"] = artifact.to_dict() if artifact else None
    payload["installed"] = is_installed(manifest, tool, platform_name)
    payload["install_dir"] = str(installation_dir(manifest, tool))
    payload["executable"] = str(executable) if executable else None
    payload["service_running"] = port_open(tool.service.port) if tool.service.port else None
    payload["endpoint"] = endpoint_view(tool, bool(payload["service_running"]))
    payload["log_path"] = str(log_path(manifest, tool))
    return payload


def collect_findings(manifest: Manifest, platform_name: str) -> list[dict[str, Any]]:
    """doctor 的检查结果；只描述状态，不改动任何东西。"""
    findings: list[dict[str, Any]] = []
    for tool in manifest.tools:
        scope = tool.id

        if tool.status == "planned":
            findings.append(
                {"tool": scope, "level": "warn", "message": "status is planned; install unavailable"}
            )
        else:
            artifact = tool.artifact_for(platform_name)
            if artifact is None:
                findings.append(
                    {"tool": scope, "level": "error", "message": f"no artifact for {platform_name}"}
                )
            else:
                if not artifact.sha256:
                    findings.append(
                        {
                            "tool": scope,
                            "level": "warn",
                            "message": "sha256 not pinned; install must be refused",
                        }
                    )
                if artifact.size <= 0:
                    findings.append(
                        {"tool": scope, "level": "warn", "message": "size not recorded"}
                    )
                if tool.kind == "desktop-gui" and not artifact.exe:
                    findings.append(
                        {"tool": scope, "level": "error", "message": "desktop-gui requires exe"}
                    )

            if is_installed(manifest, tool, platform_name):
                findings.append({"tool": scope, "level": "ok", "message": "installed"})
            else:
                findings.append({"tool": scope, "level": "warn", "message": "not installed"})

        if tool.service.port:
            reachable = port_open(tool.service.port)
            findings.append(
                {
                    "tool": scope,
                    "level": "info",
                    "message": (
                        f"service 127.0.0.1:{tool.service.port} "
                        f"{'reachable' if reachable else 'not reachable'}"
                    ),
                }
            )
    return findings


def snapshot(manifest: Manifest, platform_name: str) -> dict[str, Any]:
    """页面与脚本共用的一份完整状态。"""
    tools = [tool_payload(manifest, tool, platform_name) for tool in manifest.tools]
    findings = collect_findings(manifest, platform_name)
    return {
        "schema_version": OUTPUT_SCHEMA,
        "platform": platform_name,
        "manifest": str(manifest.path),
        "tools_root": str(manifest.tools_root),
        "tools": tools,
        "findings": findings,
        "summary": {
            "errors": sum(1 for item in findings if item["level"] == "error"),
            "warnings": sum(1 for item in findings if item["level"] == "warn"),
        },
    }
