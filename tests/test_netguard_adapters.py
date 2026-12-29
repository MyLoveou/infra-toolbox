"""netguard 适配器协议可由消费方在代码级替换，不需要修改核心。"""

from __future__ import annotations

from infra.netguard.config import PolicyConfig, TargetConfig
from infra.netguard.model import (
    ArtifactFile,
    RuleSet,
    SourceSnapshot,
    build_artifact,
    networks_digest,
)
from infra.netguard.policy import resolve_policy


class InlineSource:
    def fetch(self) -> SourceSnapshot:
        networks = ("192.0.2.0/24",)
        return SourceSnapshot(
            source_id="inline",
            kind="custom",
            origin="memory",
            fetched_at="2026-01-01T00:00:00Z",
            content_sha256=networks_digest(networks),
            networks=networks,
        )


class UppercaseRenderer:
    kind = "uppercase"

    def render(self, rules, *, policy, target, options=None):
        return build_artifact(
            target=target,
            policy=policy,
            files=[ArtifactFile("rules.txt", rules.block.to_text().upper())],
        )


class RecordingApplier:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def apply(self, rules, artifact, target, *, source_digests=None):
        self.calls.append(("apply", artifact.digest))
        return artifact.digest

    def rollback(self, target):
        self.calls.append(("rollback", target.name))


def test_custom_source_renderer_and_applier_compose_through_public_api():
    snapshot = InlineSource().fetch()
    rules = resolve_policy(
        PolicyConfig(name="demo", block_sources=["inline"]),
        {"inline": snapshot},
    )
    artifact = UppercaseRenderer().render(rules, policy="demo", target="custom")
    applier = RecordingApplier()

    result = applier.apply(rules, artifact, TargetConfig(name="custom"))
    applier.rollback(TargetConfig(name="custom"))

    assert result == artifact.digest
    assert artifact.files[0].content == "192.0.2.0/24"
    assert applier.calls == [("apply", artifact.digest), ("rollback", "custom")]
    assert isinstance(rules, RuleSet)
