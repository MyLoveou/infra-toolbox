"""错误类型与 CLI 退出码。"""

from __future__ import annotations


class NetguardError(Exception):
    """所有网守错误的基类。"""

    exit_code = 1

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ConfigError(NetguardError):
    """配置、参数或命令用法错误。"""

    exit_code = 2


class SourceError(NetguardError):
    """抓取、解析或快照损坏。"""


class PolicyError(NetguardError):
    """策略无法从快照解析。"""


class RenderError(NetguardError):
    """目标产物无法渲染。"""


class ApplyError(NetguardError):
    """写入、校验、reload 或回滚失败。"""


class GuardError(NetguardError):
    """变更 guard 拒绝应用。"""

    exit_code = 3


class BusyError(NetguardError):
    """另一个 apply / rollback 正在运行。"""

    exit_code = 75
