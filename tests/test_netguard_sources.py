"""netguard 来源：static、http-text、http-json 与错误路径。"""

from __future__ import annotations

import json

import pytest

import infra.netguard.sources as source_module
from infra.netguard.errors import ConfigError, SourceError
from infra.netguard.model import networks_digest
from infra.netguard.sources import (
    HttpJsonSource,
    HttpTextSource,
    StaticSource,
    build_source,
)


def _mock_fetch(monkeypatch: pytest.MonkeyPatch, data: bytes) -> list[tuple[str, float]]:
    calls: list[tuple[str, float]] = []

    def fake(url: str, *, timeout: float = 20.0, max_bytes: int = 1) -> bytes:
        calls.append((url, timeout))
        return data

    monkeypatch.setattr(source_module, "fetch_url", fake)
    return calls


def test_static_source_is_offline_and_canonical():
    source = StaticSource(
        "demo",
        ["192.0.2.0/25", "192.0.2.128/25", "2001:db8::/32"],
        license_text="MIT",
    )

    snapshot = source.fetch()

    assert snapshot.source_id == "demo"
    assert snapshot.kind == "static"
    assert snapshot.origin == "inline"
    assert snapshot.networks == ("192.0.2.0/24", "2001:db8::/32")
    assert snapshot.content_sha256 == networks_digest(snapshot.networks)
    assert snapshot.metadata == {"license": "MIT"}
    assert snapshot.cidr_set.to_list() == list(snapshot.networks)


def test_http_text_source(monkeypatch: pytest.MonkeyPatch):
    calls = _mock_fetch(
        monkeypatch,
        b"# comment\n192.0.2.0/25\n192.0.2.128/25\n2001:db8::/32\n",
    )
    source = HttpTextSource("text-demo", "https://example.test/list.txt", timeout=7.5)

    snapshot = source.fetch()

    assert calls == [("https://example.test/list.txt", 7.5)]
    assert snapshot.kind == "http-text"
    assert snapshot.origin == "https://example.test/list.txt"
    assert snapshot.networks == ("192.0.2.0/24", "2001:db8::/32")


def test_http_json_source_shape_and_observed_at(monkeypatch: pytest.MonkeyPatch):
    payload = {
        "creationTime": "2026-12-19T23:26:35Z",
        "prefixes": [
            {"ipv4Prefix": "216.73.216.0/22"},
            {"ipv4Prefix": "192.0.2.0/25"},
            {"ipv4Prefix": "192.0.2.128/25"},
            {"ipv6Prefix": "2001:db8::/32"},
        ],
    }
    _mock_fetch(monkeypatch, json.dumps(payload).encode())
    source = HttpJsonSource(
        "json-demo",
        "https://example.test/bots.json",
        list_path="prefixes",
        fields=["ipv4Prefix", "ipv6Prefix"],
        observed_at_path="creationTime",
        license_text="example",
    )

    snapshot = source.fetch()

    assert snapshot.kind == "http-json"
    assert snapshot.networks == ("192.0.2.0/24", "216.73.216.0/22", "2001:db8::/32")
    assert snapshot.metadata == {"license": "example", "observed_at": "2026-12-19T23:26:35Z"}


def test_http_source_rejects_bad_payloads(monkeypatch: pytest.MonkeyPatch):
    _mock_fetch(monkeypatch, b"not json")
    source = HttpJsonSource(
        "bad", "https://example.test/x", list_path="prefixes", fields=["ipv4Prefix"]
    )
    with pytest.raises(SourceError):
        source.fetch()

    cases = [
        {"prefixes": "not-a-list"},
        {"prefixes": [{"other": "192.0.2.0/24"}]},
        {"prefixes": [{"ipv4Prefix": 123}]},
        {"prefixes": [{"ipv4Prefix": "not-a-cidr"}]},
    ]
    for payload in cases:
        _mock_fetch(monkeypatch, json.dumps(payload).encode())
        with pytest.raises(SourceError):
            source.fetch()

    _mock_fetch(monkeypatch, json.dumps({"other": []}).encode())
    with pytest.raises(SourceError):
        source.fetch()


def test_http_text_rejects_bad_bytes_and_cidrs(monkeypatch: pytest.MonkeyPatch):
    _mock_fetch(monkeypatch, b"\xff\xfe")
    source = HttpTextSource("bad", "https://example.test/x")
    with pytest.raises(SourceError):
        source.fetch()

    _mock_fetch(monkeypatch, b"not-a-cidr\n")
    with pytest.raises(SourceError):
        source.fetch()


def test_empty_source_is_representable_but_has_empty_digest(monkeypatch: pytest.MonkeyPatch):
    _mock_fetch(monkeypatch, b"# only comments\n")
    snapshot = HttpTextSource("empty", "https://example.test/x").fetch()

    assert snapshot.networks == ()
    assert snapshot.content_sha256 == networks_digest(())


def test_build_source_validates_required_fields():
    source = build_source(source_id="s", kind="static", cidrs=["192.0.2.0/24"])
    assert isinstance(source, StaticSource)
    with pytest.raises(ConfigError):
        build_source(source_id="s", kind="http-text")
    with pytest.raises(ConfigError):
        build_source(source_id="s", kind="http-json", url="https://example.test/x")
    with pytest.raises(ConfigError):
        build_source(source_id="s", kind="nope")
