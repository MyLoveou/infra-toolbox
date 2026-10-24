from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .errors import NovelsError


def _parts(api_base: str) -> tuple[str, str, int]:
    parsed = urlsplit(api_base)
    scheme = parsed.scheme or "http"
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if scheme == "https" else 80)
    return scheme, host, port


def health_url(api_base: str) -> str:
    scheme, host, port = _parts(api_base)
    return f"{scheme}://{host}:{port}/healthz"


def is_healthy(api_base: str, timeout: float = 2) -> bool:
    try:
        return httpx.get(health_url(api_base), timeout=timeout).status_code == 200
    except httpx.HTTPError:
        return False


def start_service(
    api_base: str,
    infra_dir: Path,
    python: str = sys.executable,
    timeout: float = 30,
) -> subprocess.Popen:
    if not infra_dir.is_dir():
        raise NovelsError(f"infra directory not found: {infra_dir}")
    scheme, host, port = _parts(api_base)
    if scheme != "http":
        raise NovelsError("auto-start only supports http API base URLs")
    command = [
        python,
        "-m",
        "uvicorn",
        "infra.api.main:app",
        "--host",
        host,
        "--port",
        str(port),
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(
        command,
        cwd=str(infra_dir),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_healthy(api_base):
            return process
        if process.poll() is not None:
            raise NovelsError(f"infra service exited with code {process.returncode}")
        time.sleep(0.5)
    process.terminate()
    raise NovelsError("infra service startup timed out")


def stop_service(process: subprocess.Popen | None) -> None:
    if process is None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()


def ensure_service(
    api_base: str,
    infra_dir: Path | None,
    start: bool | None,
    python: str = sys.executable,
) -> subprocess.Popen | None:
    if is_healthy(api_base):
        return None
    if start is False:
        raise NovelsError(f"infra service is not reachable: {health_url(api_base)}")
    if infra_dir is None:
        raise NovelsError(
            "infra service is not running; use --infra-dir or --no-start-service"
        )
    return start_service(api_base, infra_dir, python=python)
