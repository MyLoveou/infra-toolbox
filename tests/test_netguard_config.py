"""netguard TOML 配置与内置预设。"""

from __future__ import annotations

from pathlib import Path

import pytest

from infra.netguard.config import builtin_presets, load_config, load_preset
from infra.netguard.errors import ConfigError


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "netguard.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _base(tmp_path: Path) -> str:
    output = (tmp_path / "out" / "deny.conf").as_posix()
    (tmp_path / "out").mkdir(exist_ok=True)
    return f"""
[sources.demo]
kind = "static"
cidrs = ["192.0.2.0/24"]

[policies.demo]
block_sources = ["demo"]

[targets.t]
kind = "nginx"
response = 403
output = "{output}"
"""


def test_valid_config_and_defaults(tmp_path: Path):
    config = load_config(_write(tmp_path, _base(tmp_path)))

    assert list(config.sources) == ["demo"]
    assert config.sources["demo"].kind == "static"
    assert config.targets["t"].output == (tmp_path / "out" / "deny.conf").as_posix()
    assert config.targets["t"].service == "nginx"
    assert config.guard.max_added == 100
    assert config.guard.max_removed == 100


def test_builtin_preset_is_loaded_through_generic_source(tmp_path: Path):
    assert "anthropic-crawlers" in builtin_presets()

    config = load_preset("anthropic-crawlers")

    assert list(config.sources) == ["anthropic-crawlers"]
    assert config.sources["anthropic-crawlers"].kind == "http-json"
    assert config.sources["anthropic-crawlers"].url == "https://claude.com/crawling/bots.json"
    assert config.sources["anthropic-crawlers"].observed_at_path == "creationTime"
    assert config.policies["anthropic-crawlers"].block_sources == ("anthropic-crawlers",)
    assert config.targets["nginx-http"].response == 403
    assert config.targets["nginx-http"].output == (
        "/etc/nginx/conf.d/infra-netguard-anthropic-crawlers.conf"
    )


def test_unknown_fields_are_rejected(tmp_path: Path):
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, _base(tmp_path) + '\n[bogus]\nx = 1\n'))
    with pytest.raises(ConfigError):
        load_config(
            _write(
                tmp_path,
                _base(tmp_path).replace('cidrs = ["192.0.2.0/24"]', 'cidrs = ["192.0.2.0/24"]\nbogus = 1'),
            )
        )
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, _base(tmp_path) + "\n[guard]\nmax_added = 1\nbogus = 2\n"))


def test_bad_policy_references(tmp_path: Path):
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, _base(tmp_path).replace('["demo"]', '["missing"]')))
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, _base(tmp_path).replace('block_sources = ["demo"]', 'block_sources = []')))
    with pytest.raises(ConfigError):
        load_config(
            _write(tmp_path, _base(tmp_path).replace('block_sources = ["demo"]', 'block_sources = ["demo", "demo"]'))
        )
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, _base(tmp_path).replace('block_sources = ["demo"]', 'block_sources = ["demo"]\nallow = ["bad"]')))


def test_target_validation(tmp_path: Path):
    base = _base(tmp_path)
    output = (tmp_path / "out" / "deny.conf").as_posix()
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, base.replace('kind = "nginx"\n', '')))
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, base.replace("response = 403", "response = 404")))
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, base.replace(f'output = "{output}"', 'output = "relative.conf"')))
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, base.replace(f'output = "{output}"', 'service = "bad name"\noutput = "x"')))
    with pytest.raises(ConfigError):
        weird = base.replace(
            f'output = "{output}"',
            f'output = "{output}"\nhttp_output = "{(tmp_path / "out" / "geo.conf").as_posix()}"',
        )
        load_config(_write(tmp_path, weird))

    fake_geo = (tmp_path / "out" / "geo.conf").as_posix()
    fake_return = (tmp_path / "out" / "return.inc").as_posix()
    good_451 = base.replace(
        f'response = 403\noutput = "{output}"',
        f'response = 451\nhttp_output = "{fake_geo}"\nserver_output = "{fake_return}"',
    )
    config = load_config(_write(tmp_path, good_451))
    assert config.targets["t"].response == 451
    assert config.targets["t"].http_output == fake_geo

    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, good_451.replace("server_output", "output")))
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, good_451.replace(fake_return, fake_geo)))


def test_source_validation(tmp_path: Path):
    base = _base(tmp_path)
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, base.replace('kind = "static"', 'kind = "nope"', 1)))
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, base.replace('cidrs = ["192.0.2.0/24"]', 'cidrs = ["bad"]')))
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, base.replace('cidrs = ["192.0.2.0/24"]', 'url = "ftp://x"\ncidrs = ["192.0.2.0/24"]')))
    with pytest.raises(ConfigError):
        load_config(
            _write(
                tmp_path,
                base.replace(
                    '[sources.demo]\nkind = "static"\ncidrs = ["192.0.2.0/24"]',
                    '[sources.demo]\nkind = "http-json"\nurl = "https://example.test/x"\nlist_path = "prefixes"',
                ),
            )
        )
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, base + "\n[guard]\nmax_added = -1\n"))


def test_missing_or_invalid_preset(tmp_path: Path):
    with pytest.raises(ConfigError):
        load_preset("no-such-preset")
    with pytest.raises(ConfigError):
        load_preset("../outside")
    path = tmp_path / "custom.toml"
    path.write_text(_base(tmp_path), encoding="utf-8")
    assert "demo" in load_preset(str(path)).policies
