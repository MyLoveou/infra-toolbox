"""infra-netguard：通用 IP 封禁基础能力。

公开入口以规则模型和适配器协议为主；CLI 只是配置与适配器的组合根。
"""

from infra.netguard._version import VERSION as __version__
from infra.netguard.applier import Applier, NginxApplier
from infra.netguard.config import (
    Config,
    GuardConfig,
    PolicyConfig,
    SourceConfig,
    TargetConfig,
    load_config,
    load_preset,
    make_source,
)
from infra.netguard.errors import (
    ApplyError,
    BusyError,
    ConfigError,
    GuardError,
    NetguardError,
    PolicyError,
    RenderError,
    SourceError,
)
from infra.netguard.model import (
    ApplyRecord,
    ArtifactFile,
    CidrSet,
    RenderedArtifact,
    RuleDiff,
    RuleSet,
    SourceSnapshot,
)
from infra.netguard.renderers import Renderer, get_renderer
from infra.netguard.sources import Source, build_source

__all__ = [
    "Applier",
    "ApplyError",
    "ApplyRecord",
    "ArtifactFile",
    "BusyError",
    "CidrSet",
    "Config",
    "ConfigError",
    "GuardConfig",
    "GuardError",
    "NetguardError",
    "NginxApplier",
    "PolicyConfig",
    "PolicyError",
    "RenderError",
    "RenderedArtifact",
    "Renderer",
    "RuleDiff",
    "RuleSet",
    "Source",
    "SourceConfig",
    "SourceError",
    "SourceSnapshot",
    "TargetConfig",
    "__version__",
    "build_source",
    "get_renderer",
    "load_config",
    "load_preset",
    "make_source",
]
