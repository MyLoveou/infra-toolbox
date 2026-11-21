"""启动器的本地 HTTP 服务。

窗口不直接操作进程与文件，只打这里的接口。服务只绑回环地址，且每个请求都要
带启动时生成的 token；SSE 只推"状态与进度"，日志走增量拉取。
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import logs
from .errors import InfraToolsError, ManifestError
from .health import wait_ready
from .install import install_tool
from .layout import installation_dir
from .manifest import Manifest, is_loopback_url
from .platforms import current_platform
from .process import launch, status, stop
from .state import port_open, snapshot

TOKEN_HEADER = "X-Infra-Token"


class EventBus:
    """极简发布订阅：SSE 连接各拿一个队列。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue[dict[str, Any]]] = []

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        channel: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.append(channel)
        return channel

    def unsubscribe(self, channel: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            if channel in self._subscribers:
                self._subscribers.remove(channel)

    def publish(self, event: dict[str, Any]) -> None:
        with self._lock:
            channels = list(self._subscribers)
        for channel in channels:
            with contextlib.suppress(queue.Full):
                channel.put_nowait(event)


def _reveal_path(path: str) -> None:
    """用系统文件管理器打开目录（Windows 用资源管理器）。"""
    if sys.platform == "win32":
        os.startfile(path)
        return
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([opener, path])


@dataclass
class Session:
    """一次服务进程的运行上下文。"""

    manifest: Manifest
    token: str
    opener: Callable[[str], None] = webbrowser.open
    revealer: Callable[[str], None] = _reveal_path
    platform: str = field(default_factory=current_platform)
    bus: EventBus = field(default_factory=EventBus)
    installing: set[str] = field(default_factory=set)
    opening: set[str] = field(default_factory=set)


def _tool(session: Session, tool_id: str):
    return session.manifest.tool(tool_id)


def _snapshot(session: Session) -> dict[str, Any]:
    data = snapshot(session.manifest, session.platform)
    for item in data["tools"]:
        tool = session.manifest.tool(item["id"])
        item["run"] = status(session.manifest, tool, tool.service.port)
    return data


def _start_install(session: Session, tool) -> None:
    if tool.id in session.installing:
        return
    session.installing.add(tool.id)

    def work() -> None:
        try:
            target = install_tool(
                session.manifest,
                tool,
                session.platform,
                on_progress=lambda stage, done, total: session.bus.publish(
                    {
                        "type": "install_progress",
                        "tool": tool.id,
                        "stage": stage,
                        "done": done,
                        "total": total,
                    }
                ),
            )
        except (InfraToolsError, OSError) as error:
            session.bus.publish({"type": "install_failed", "tool": tool.id, "message": str(error)})
        else:
            session.bus.publish(
                {"type": "install_done", "tool": tool.id, "install_dir": str(target)}
            )
        finally:
            session.installing.discard(tool.id)

    threading.Thread(target=work, daemon=True).start()


def _start_tool(session: Session, tool) -> dict[str, Any]:
    state = launch(session.manifest, tool, session.platform)
    session.bus.publish({"type": "started", "tool": tool.id, "pid": state.pid})
    _schedule_open(session, tool)
    return state.to_dict()


def _schedule_open(session: Session, tool) -> None:
    ui_url = tool.service.ui_url
    if not ui_url or tool.id in session.opening:
        return
    session.opening.add(tool.id)

    def wait() -> None:
        probe_url = tool.service.health or ui_url
        try:
            ready = wait_ready(probe_url, timeout=30.0)
        finally:
            session.opening.discard(tool.id)
        if ready:
            with contextlib.suppress(OSError):
                session.opener(ui_url)
            session.bus.publish({"type": "opened", "tool": tool.id, "url": ui_url})
        else:
            session.bus.publish({"type": "health_timeout", "tool": tool.id, "url": ui_url})

    threading.Thread(target=wait, daemon=True).start()


def build_handler(session: Session) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "infra-tools"
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers", f"Authorization, Content-Type, {TOKEN_HEADER}"
            )

        def _dispatch(self, method: str) -> None:
            parts = urlsplit(self.path)
            segments = [item for item in parts.path.split("/") if item]
            query = parse_qs(parts.query)

            if parts.path == "/health":
                return self._json(HTTPStatus.OK, {"status": "ok"})
            if not self._authorized():
                return self._json(
                    HTTPStatus.UNAUTHORIZED,
                    {"error": {"code": "unauthorized", "message": "missing or invalid token"}},
                )

            try:
                return self._route(method, segments, query, session)
            except ManifestError as error:
                return self._json(
                    HTTPStatus.NOT_FOUND, {"error": {"code": "unknown_tool", "message": str(error)}}
                )
            except InfraToolsError as error:
                return self._json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": {"code": "tool_error", "message": str(error)}},
                )

        def _route(
            self,
            method: str,
            segments: list[str],
            query: dict[str, list[str]],
            active: Session,
        ) -> None:
            if segments[:2] != ["api", "tools"]:
                if method == "GET" and segments == ["api", "state"]:
                    return self._json(HTTPStatus.OK, _snapshot(active))
                if method == "GET" and segments == ["api", "events"]:
                    return self._events(active)
                return self._json(
                    HTTPStatus.NOT_FOUND, {"error": {"code": "not_found", "message": self.path}}
                )

            if len(segments) == 2:
                return self._json(HTTPStatus.OK, _snapshot(active))

            tool = _tool(active, segments[2])
            action = segments[3] if len(segments) > 3 else ""

            if method == "POST" and action == "install":
                _start_install(active, tool)
                return self._json(HTTPStatus.ACCEPTED, {"tool": tool.id, "state": "installing"})

            if method == "POST" and action == "start":
                return self._json(HTTPStatus.ACCEPTED, _start_tool(active, tool))

            if method == "POST" and action == "stop":
                return self._json(
                    HTTPStatus.OK, {"tool": tool.id, "stopped": stop(active.manifest, tool)}
                )

            if method == "POST" and action == "open":
                return self._open(active, tool)

            if method == "POST" and action == "reveal":
                return self._reveal(active, tool)

            if method == "GET" and action == "logs":
                offset = int((query.get("offset") or ["0"])[0] or 0)
                lines, next_offset = logs.tail(
                    logs.log_path(active.manifest, tool), offset=offset
                )
                return self._json(
                    HTTPStatus.OK,
                    {"tool": tool.id, "lines": lines, "next_offset": next_offset},
                )

            if method == "POST" and action == "logs" and len(segments) > 4 and segments[4] == "clear":
                logs.clear(logs.log_path(active.manifest, tool))
                return self._json(HTTPStatus.OK, {"tool": tool.id, "cleared": True})

            return self._json(
                HTTPStatus.NOT_FOUND, {"error": {"code": "not_found", "message": self.path}}
            )

        def _open(self, active: Session, tool) -> None:
            url = tool.service.ui_url
            if not url:
                return self._json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": {"code": "no_address", "message": f"{tool.id} has no ui_url"}},
                )
            if not is_loopback_url(url):
                return self._json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": {"code": "unsafe_url", "message": url}},
                )
            if tool.service.port and not port_open(tool.service.port):
                return self._json(
                    HTTPStatus.CONFLICT,
                    {
                        "error": {
                            "code": "not_ready",
                            "message": f"{tool.id} is not listening on {tool.service.port}",
                        }
                    },
                )
            with contextlib.suppress(OSError):
                active.opener(url)
            return self._json(HTTPStatus.OK, {"opened": True, "url": url})

        def _reveal(self, active: Session, tool) -> None:
            path = installation_dir(active.manifest, tool)
            if not path.is_dir():
                return self._json(
                    HTTPStatus.CONFLICT,
                    {"error": {"code": "not_installed", "message": str(path)}},
                )
            with contextlib.suppress(OSError):
                active.revealer(str(path))
            return self._json(HTTPStatus.OK, {"revealed": True, "path": str(path)})

        def _events(self, active: Session) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self._cors()
            self.end_headers()
            channel = active.bus.subscribe()
            try:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                while True:
                    try:
                        event = channel.get(timeout=15.0)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        continue
                    body = json.dumps(event, ensure_ascii=False)
                    self.wfile.write(f"data: {body}\n\n".encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return
            finally:
                active.bus.unsubscribe(channel)

        def _authorized(self) -> bool:
            header = self.headers.get("Authorization", "")
            if header.startswith("Bearer "):
                return secrets.compare_digest(header[7:].strip(), session.token)
            provided = self.headers.get(TOKEN_HEADER, "")
            return secrets.compare_digest(provided, session.token)

        def _json(self, status_code: HTTPStatus, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)


def serve(
    manifest: Manifest,
    host: str = "127.0.0.1",
    port: int = 0,
    token: str = "",
    open_browser: bool = True,
) -> int:
    """启动服务并阻塞，直到被中断。"""
    session = Session(
        manifest=manifest,
        token=token or secrets.token_urlsafe(24),
        opener=webbrowser.open if open_browser else (lambda url: None),
    )
    server = Server((host, port), build_handler(session))
    actual = server.server_address[1]
    print(
        json.dumps(
            {"event": "listening", "host": host, "port": actual, "token": session.token},
            ensure_ascii=False,
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
