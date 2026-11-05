import json
from pathlib import Path

import pytest

try:
    from fastapi.testclient import TestClient

    from infra.api.main import app
except Exception:
    TestClient = None
    app = None

from infra.catalog import (
    build_catalog,
    build_mcp_tools,
    load_catalog,
    load_openapi,
    render_html,
    render_llms_txt,
    render_mcp_tools,
    render_min_json,
    validate_catalog,
    write_outputs,
)

requires_service = pytest.mark.skipif(app is None, reason="infra-service not installed")


def test_catalog_is_valid_and_unique():
    catalog = load_catalog()
    validate_catalog(catalog)

    layer_ids = {layer["id"] for layer in catalog["layers"]}
    capability_ids = [capability["id"] for capability in catalog["capabilities"]]

    assert len(capability_ids) == len(set(capability_ids))
    assert all(capability["layer"] in layer_ids for capability in catalog["capabilities"])
    assert any(capability["id"] == "platforms.novels" for capability in catalog["capabilities"])


def test_build_catalog_merges_documented_endpoints():
    catalog = build_catalog(load_catalog(), None)
    endpoints = {(item["method"], item["path"]) for item in catalog["api"]["endpoints"]}

    assert ("GET", "/api/v1/pools") in endpoints
    assert ("GET", "/api/v1/novels/search") in endpoints
    assert ("GET", "/api/v1/capabilities") in endpoints


def test_render_html_contains_navigation_data():
    catalog = build_catalog(load_catalog(), None)
    page = render_html(catalog)

    assert "通用二方基础设施" in page
    assert "平台适配器注册表" in page
    assert 'id="search"' in page
    assert 'id="layer-filter"' in page
    assert "/api/v1/novels/search" in page
    assert 'id="cap-platforms-fanqie"' in page
    assert 'rel="describedby" href="llms.txt"' in page


def test_llms_txt_lists_every_capability():
    catalog = build_catalog(load_catalog(), None)
    text = render_llms_txt(catalog)

    assert text.startswith("# ")
    assert "catalog.min.json" in text
    assert "index.html#cap-media-convert" in text
    assert "何时用：" in text
    for capability in catalog["capabilities"]:
        assert capability["id"] in text


def test_min_json_keeps_selection_fields_only():
    catalog = build_catalog(load_catalog(), None)
    payload = json.loads(render_min_json(catalog))

    assert payload["project"]["name"] == "infra"
    assert len(payload["capabilities"]) == len(catalog["capabilities"])
    assert len(payload["commands"]) == len(catalog["commands"])
    first = payload["capabilities"][0]
    assert {"id", "summary", "status"} <= set(first)
    assert "notes" not in first
    assert "examples" not in first


def test_write_outputs_include_ai_files(tmp_path):
    catalog = build_catalog(load_catalog(), None)
    written = write_outputs(catalog, tmp_path, None)
    names = {path.name for path in written}

    assert {"catalog.json", "catalog.min.json", "llms.txt", "index.html"} <= names
    assert "mcp.json" not in names
    assert (tmp_path / "llms.txt").read_text(encoding="utf-8").startswith("# ")
    assert json.loads((tmp_path / "catalog.min.json").read_text(encoding="utf-8"))


@requires_service
def test_mcp_tools_cover_openapi_endpoints():
    openapi = app.openapi()
    catalog = build_catalog(load_catalog(), openapi)
    payload = json.loads(render_mcp_tools(catalog, openapi))
    tools = {tool["name"]: tool for tool in payload["tools"]}

    assert payload["server"]["name"] == "infra"
    assert len(tools) == sum(len(operations) for operations in openapi["paths"].values())

    search = tools["novels_search"]
    assert search["inputSchema"]["required"] == ["q"]
    assert search["inputSchema"]["properties"]["page"]["type"] == "integer"
    assert search["annotations"]["readOnlyHint"] is True

    acquire = tools["pools_acquire"]
    assert acquire["inputSchema"]["required"] == ["pool"]
    assert "count" in acquire["inputSchema"]["properties"]
    assert "X-API-Key" not in acquire["inputSchema"]["properties"]
    assert acquire["annotations"]["readOnlyHint"] is False


@requires_service
def test_write_outputs_with_openapi_adds_mcp(tmp_path):
    openapi = app.openapi()
    catalog = build_catalog(load_catalog(), openapi)
    written = write_outputs(catalog, tmp_path, openapi)
    payload = json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))

    assert "mcp.json" in {path.name for path in written}
    assert payload["tools"]
    assert build_mcp_tools(catalog, openapi)


@requires_service
def test_capabilities_endpoint_is_public():
    response = TestClient(app).get("/api/v1/capabilities")

    assert response.status_code == 200
    payload = response.json()
    assert payload["code"] == 0
    assert payload["data"]["project"]["name"] == "infra"
    assert payload["data"]["capabilities"]


def test_load_openapi_reads_file(tmp_path):
    path = tmp_path / "openapi.json"
    path.write_text(json.dumps({"openapi": "3.1.0", "paths": {}}), encoding="utf-8")

    assert load_openapi(path)["openapi"] == "3.1.0"
    assert load_openapi(tmp_path / "missing.json") is None


def test_catalog_package_does_not_import_service():
    source = (
        Path(__file__).resolve().parents[1]
        / "packages"
        / "infra-catalog"
        / "src"
        / "infra"
        / "catalog"
        / "__init__.py"
    )

    text = source.read_text(encoding="utf-8")

    assert "from infra.api" not in text
    assert "import infra.api" not in text
