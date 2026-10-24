"""Optional novel lookup and metadata-card workflow."""

from infra.novels.api import NovelsApi
from infra.novels.errors import NovelsError

__all__ = ["NovelsApi", "NovelsError"]
