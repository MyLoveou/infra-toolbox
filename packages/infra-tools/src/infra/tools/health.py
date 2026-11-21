"""服务就绪轮询。

工具的界面只有在服务真的能用时才值得打开。这里把"探测"和"等待"分开：
等待逻辑是纯函数（可注入时钟与 sleep），探测默认走 HTTP，测试里换成假服务。
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request
from collections.abc import Callable

Probe = Callable[[str], bool]


def http_probe(url: str, timeout: float = 2.0) -> bool:
    """2xx/3xx 视为就绪；连接失败、超时、非法 URL 都算未就绪。"""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= response.status < 400
    except (urllib.error.URLError, OSError, ValueError):
        return False


def wait_ready(
    url: str,
    timeout: float = 30.0,
    interval: float = 0.5,
    max_interval: float = 2.0,
    probe: Probe = http_probe,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """轮询直到就绪或超时；返回是否就绪。"""
    if not url:
        return False

    deadline = clock() + timeout
    delay = interval
    while True:
        if probe(url):
            return True
        remaining = deadline - clock()
        if remaining <= 0:
            return False
        sleep(min(delay, remaining))
        delay = min(delay * 2, max_interval)
