class InfraToolsError(RuntimeError):
    """Raised when a tool manifest or a tool installation cannot be resolved."""


class ManifestError(InfraToolsError):
    """Raised when tools.toml is missing or violates the manifest contract."""
