"""工具访问地址的视图模型。

判定规则只在这里实现一次：界面直接渲染，不再自己拼 URL 或猜就绪状态。
"""

from __future__ import annotations

from typing import Any

from .models import Tool


def endpoint_view(tool: Tool, ready: bool) -> dict[str, Any]:
    """把一个工具的 `ui_url` 折叠成界面可直接渲染的形态。"""
    url = tool.service.ui_url.strip()
    if not url:
        return {"url": "", "ready": False, "kind": "none"}
    return {"url": url, "ready": bool(ready), "kind": "web"}
