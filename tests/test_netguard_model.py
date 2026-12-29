"""netguard 规则模型：CIDR 集合、允许优先、快照与差异。"""

from __future__ import annotations

import pytest

from infra.netguard.errors import SourceError
from infra.netguard.model import CidrSet, RuleSet, SourceSnapshot, networks_digest


def test_cidr_set_normalizes_and_collapses():
    items = CidrSet(
        [
            "192.0.2.0/25",
            "192.0.2.128/25",
            "192.0.2.1/32",
            "192.0.2.5/24",
            "2001:db8::/33",
            "2001:db8:8000::/33",
        ]
    )

    assert items.to_list() == ["192.0.2.0/24", "2001:db8::/32"]
    assert len(items) == 2
    assert "192.0.2.99" in items
    assert "2001:db8::1" in items
    assert "198.51.100.1" not in items


def test_cidr_set_operations_for_both_families():
    first = CidrSet(["192.0.2.0/24", "2001:db8::/32"])
    second = CidrSet(["192.0.2.0/25", "192.0.2.128/26"])

    assert first.intersection(second).to_list() == ["192.0.2.0/25", "192.0.2.128/26"]
    assert first.difference(second).to_list() == [
        "192.0.2.192/26",
        "2001:db8::/32",
    ]
    assert first.union(second).to_list() == ["192.0.2.0/24", "2001:db8::/32"]
    assert CidrSet(["2001:db8::/32"]).difference(CidrSet(["2001:db8::/33"])).to_list() == [
        "2001:db8:8000::/33"
    ]


def test_text_input_and_invalid_values():
    parsed = CidrSet.from_text("# comment\n192.0.2.0/24  # inline\n\n2001:db8::/32\n")

    assert parsed.to_list() == ["192.0.2.0/24", "2001:db8::/32"]
    with pytest.raises(ValueError):
        CidrSet(["not-a-cidr"])
    with pytest.raises(ValueError):
        CidrSet(["192.0.2.0/33"])
    with pytest.raises(TypeError):
        CidrSet([123])  # type: ignore[list-item]
    with pytest.raises(ValueError):
        parsed.contains("not-an-ip")
    with pytest.raises(TypeError):
        parsed.contains(123)  # type: ignore[arg-type]


def test_rule_set_allow_wins_and_block_is_effective():
    rules = RuleSet.from_cidrs(
        block=["192.0.2.0/24", "2001:db8::/32"],
        allow=["192.0.2.7/32", "2001:db8::1/128"],
        sources=["demo"],
    )

    assert rules.sources == ("demo",)
    assert rules.decision("192.0.2.7") == "allow"
    assert rules.decision("192.0.2.8") == "block"
    assert rules.decision("2001:db8::1") == "allow"
    assert rules.decision("2001:db8::2") == "block"
    assert rules.decision("198.51.100.1") == "default"
    assert "192.0.2.7" not in rules.block
    assert "192.0.2.8" in rules.block
    assert "192.0.2.7" in rules.allow
    with pytest.raises(ValueError):
        rules.decision("not-an-ip")


def test_rule_set_diff_reports_effective_changes():
    previous = RuleSet.from_cidrs(block=["192.0.2.0/25", "198.51.100.0/24"])
    current = RuleSet.from_cidrs(block=["192.0.2.0/24", "203.0.113.0/24"])

    diff = current.diff(previous)

    assert diff.added.to_list() == ["192.0.2.128/25", "203.0.113.0/24"]
    assert diff.removed.to_list() == ["198.51.100.0/24"]
    assert current.diff(current).is_empty


def test_rule_set_dict_roundtrip():
    rules = RuleSet.from_cidrs(block=["192.0.2.0/24"], allow=["192.0.2.7/32"], sources=["x"])

    restored = RuleSet.from_dict(rules.to_dict())

    assert restored == rules
    assert restored.decision("192.0.2.7") == "allow"


def _snapshot() -> SourceSnapshot:
    networks = ("192.0.2.0/24",)
    return SourceSnapshot(
        source_id="demo",
        kind="static",
        origin="inline",
        fetched_at="2026-01-01T00:00:00Z",
        content_sha256=networks_digest(networks),
        networks=networks,
        metadata={"license": "MIT"},
    )


def test_snapshot_roundtrip_and_tamper_detection():
    snapshot = _snapshot()

    restored = SourceSnapshot.from_dict(snapshot.to_dict())

    assert restored == snapshot
    tampered = snapshot.to_dict()
    tampered["content_sha256"] = "0" * 64
    with pytest.raises(SourceError):
        SourceSnapshot.from_dict(tampered)
    with pytest.raises(SourceError):
        SourceSnapshot.from_dict({**snapshot.to_dict(), "schema_version": 99})


def test_snapshot_requires_canonical_networks():
    networks = ("192.0.2.0/25", "192.0.2.128/25")
    raw = _snapshot().to_dict()
    raw["networks"] = list(networks)
    raw["content_sha256"] = networks_digest(networks)

    with pytest.raises(SourceError):
        SourceSnapshot.from_dict(raw)
