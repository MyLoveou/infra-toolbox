"""项目能力目录。

`project.json` 是结构化的事实来源；本模块负责校验、合并 OpenAPI 文件，
并生成机器可读的 `catalog.json` / `catalog.min.json`、给 AI 的 `llms.txt`
以及静态 HTML 浏览器。OpenAPI 从文件读取，不 import 服务应用。
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import html
import json
import re
import sys
from importlib import resources
from pathlib import Path
from typing import Any

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head"}
_TOOL_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _resource_text(name: str) -> str:
    return resources.files(__package__).joinpath(name).read_text(encoding="utf-8")


def load_catalog(path: str | Path | None = None) -> dict[str, Any]:
    """读取目录源文件；不传 path 时读取包内 project.json。"""
    if path is not None:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return json.loads(_resource_text("project.json"))


def load_schema(path: str | Path | None = None) -> dict[str, Any]:
    if path is not None:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return json.loads(_resource_text("schema.json"))


def validate_catalog(catalog: dict[str, Any], schema: dict[str, Any] | None = None) -> None:
    """JSON Schema + 引用完整性校验。"""
    try:
        import jsonschema
    except ImportError:
        jsonschema = None

    if jsonschema is not None:
        jsonschema.validate(catalog, schema or load_schema())

    layers = {layer["id"] for layer in catalog["layers"]}
    capability_ids: set[str] = set()
    for capability in catalog["capabilities"]:
        if capability["id"] in capability_ids:
            raise ValueError(f"duplicate capability id: {capability['id']}")
        capability_ids.add(capability["id"])
        if capability["layer"] not in layers:
            raise ValueError(f"unknown layer for {capability['id']}: {capability['layer']}")

    for command in catalog["commands"]:
        if command["layer"] not in layers:
            raise ValueError(f"unknown layer for command {command['id']}: {command['layer']}")

    for key in catalog["api"]["endpoint_docs"]:
        method, _, _path = key.partition(" ")
        if method.lower() not in HTTP_METHODS or not _path.startswith("/"):
            raise ValueError(f"invalid endpoint doc key: {key}")


def load_openapi(path: str | Path) -> dict[str, Any] | None:
    """读取 OpenAPI JSON 文件；不存在时返回 None。

    目录生成不再 import 服务应用，避免 catalog 反向依赖 `infra.api`。
    """
    file = Path(path)
    if not file.exists():
        return None
    return json.loads(file.read_text(encoding="utf-8"))


def merge_endpoints(
    catalog: dict[str, Any],
    openapi: dict[str, Any] | None,
) -> dict[str, Any]:
    """把手写 endpoint_docs 与 OpenAPI 实际路径合并。"""
    result = copy.deepcopy(catalog)
    docs = result["api"].get("endpoint_docs", {})
    endpoints: list[dict[str, Any]] = []

    if openapi:
        paths = openapi.get("paths", {})
        for path, operations in paths.items():
            for method, spec in operations.items():
                if method.lower() not in HTTP_METHODS:
                    continue
                key = f"{method.upper()} {path}"
                endpoints.append(
                    {
                        "method": method.upper(),
                        "path": path,
                        "summary": docs.get(key)
                        or spec.get("summary")
                        or spec.get("description")
                        or "",
                        "operation_id": spec.get("operationId", ""),
                        "tags": spec.get("tags", []),
                    }
                )
    else:
        for key, summary in docs.items():
            method, _, path = key.partition(" ")
            endpoints.append(
                {
                    "method": method.upper(),
                    "path": path,
                    "summary": summary,
                    "operation_id": "",
                    "tags": [],
                }
            )

    endpoints.sort(key=lambda item: (item["path"], item["method"]))
    result["api"]["endpoints"] = endpoints
    return result


def build_catalog(
    catalog: dict[str, Any] | None = None,
    openapi: dict[str, Any] | None = None,
) -> dict[str, Any]:
    source = catalog if catalog is not None else load_catalog()
    validate_catalog(source)
    return merge_endpoints(source, openapi)


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _anchor(capability_id: str) -> str:
    """能力在 index.html 里的锚点，避免 id 里出现点号。"""
    return "cap-" + capability_id.replace(".", "-")


def _capability_cards(catalog: dict[str, Any]) -> str:
    layer_titles = {layer["id"]: layer["title"] for layer in catalog["layers"]}
    cards: list[str] = []
    for cap in catalog["capabilities"]:
        search = " ".join(
            [
                cap["id"],
                cap["title"],
                cap["summary"],
                cap.get("module", ""),
                " ".join(cap.get("tags", [])),
                " ".join(cap.get("entrypoints", [])),
            ]
        ).lower()
        tags = "".join(f'<span class="tag">{_e(tag)}</span>' for tag in cap.get("tags", []))
        entrypoints = "".join(
            f"<li><code>{_e(item)}</code></li>" for item in cap.get("entrypoints", [])
        )
        notes = f'<p class="notes">{_e(cap["notes"])}</p>' if cap.get("notes") else ""
        cards.append(
            f"""
<article class="capability-card" id="{_e(_anchor(cap["id"]))}" data-layer="{_e(cap["layer"])}" data-kind="{_e(cap["kind"])}" data-search="{_e(search)}">
  <div class="card-top">
    <span class="kind">{_e(cap["kind"])}</span>
    <span class="status status-{_e(cap["status"])}">{_e(cap["status"])}</span>
  </div>
  <h3>{_e(cap["title"])}</h3>
  <p class="muted">{_e(cap.get("module") or layer_titles.get(cap["layer"], cap["layer"]))}</p>
  <p>{_e(cap["summary"])}</p>
  <div class="tags">{tags}</div>
  <ul class="entrypoints">{entrypoints}</ul>
  {notes}
</article>"""
        )
    return "\n".join(cards)


def _layer_cards(catalog: dict[str, Any]) -> str:
    cards: list[str] = []
    for layer in catalog["layers"]:
        install = f"<p><strong>安装：</strong><code>{_e(layer['install'])}</code></p>" if layer.get("install") else ""
        run = f"<p><strong>运行：</strong><code>{_e(layer['run'])}</code></p>" if layer.get("run") else ""
        modules = "".join(f"<span class=\"tag\">{_e(module)}</span>" for module in layer["modules"])
        cards.append(
            f"""
<article class="layer-card">
  <div class="card-top"><span class="kind">{_e(layer["runtime"])}</span></div>
  <h3>{_e(layer["title"])}</h3>
  <p>{_e(layer["description"])}</p>
  {install}{run}
  <div class="tags">{modules}</div>
</article>"""
        )
    return "\n".join(cards)


def _endpoint_rows(catalog: dict[str, Any]) -> str:
    rows: list[str] = []
    for endpoint in catalog["api"].get("endpoints", []):
        method = endpoint["method"].lower()
        rows.append(
            f"""
<tr>
  <td><span class="method method-{_e(method)}">{_e(endpoint["method"])}</span></td>
  <td><code>{_e(endpoint["path"])}</code></td>
  <td>{_e(endpoint.get("summary", ""))}</td>
</tr>"""
        )
    return "\n".join(rows)


def _command_rows(catalog: dict[str, Any]) -> str:
    rows: list[str] = []
    for command in catalog["commands"]:
        rows.append(
            f"""
<tr>
  <td>{_e(command["label"])}</td>
  <td><code>{_e(command["command"])}</code></td>
  <td>{_e(command["layer"])}</td>
</tr>"""
        )
    return "\n".join(rows)


def _package_cards(catalog: dict[str, Any]) -> str:
    cards: list[str] = []
    for package in catalog["packages"]:
        cards.append(
            f"""
<div class="mini-card">
  <strong>{_e(package["name"])}</strong>
  <span class="muted">{_e(package["type"])} · {_e(package["version"])}</span>
  <p>{_e(package.get("description", ""))}</p>
  <code>{_e(package.get("install", ""))}</code>
</div>"""
        )
    return "\n".join(cards)


def _video_cards(catalog: dict[str, Any]) -> str:
    cards: list[str] = []
    for template in catalog.get("video_templates", []):
        cards.append(
            f"""
<div class="mini-card">
  <strong>{_e(template["title"])}</strong>
  <span class="muted">{_e(template["id"])}</span>
  <p>{_e(template["summary"])}</p>
  <code>{_e(template["data_contract"])}</code>
</div>"""
        )
    return "\n".join(cards)


def render_html(catalog: dict[str, Any]) -> str:
    layer_options = "".join(
        f'<option value="{_e(layer["id"])}">{_e(layer["title"])}</option>'
        for layer in catalog["layers"]
    )
    kinds = sorted({cap["kind"] for cap in catalog["capabilities"]})
    kind_options = "".join(f'<option value="{_e(kind)}">{_e(kind)}</option>' for kind in kinds)
    endpoint_count = len(catalog["api"].get("endpoints", []))
    layer_count = len(catalog["layers"])
    capability_count = len(catalog["capabilities"])

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(catalog["project"]["title"])} · 能力目录</title>
<link rel="describedby" href="llms.txt">
<style>
:root {{
  color-scheme: dark;
  --bg: #080b12;
  --panel: #101725;
  --panel-2: #151f31;
  --text: #e8eefc;
  --muted: #8fa0bd;
  --border: #243149;
  --accent: #60a5fa;
  --accent-2: #a78bfa;
  --green: #4ade80;
  --yellow: #fbbf24;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: radial-gradient(circle at 10% 0%, #14233d 0%, var(--bg) 42%);
  color: var(--text);
  font: 15px/1.6 ui-sans-serif, system-ui, 'Noto Sans SC', 'PingFang SC', 'Microsoft YaHei', sans-serif;
}}
a {{ color: var(--accent); }}
code {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 0.88em; }}
.wrap {{ max-width: 1280px; margin: 0 auto; padding: 48px 24px 80px; }}
.hero {{ display: grid; gap: 18px; margin-bottom: 36px; }}
.eyebrow {{ color: var(--accent); font-size: 12px; letter-spacing: .16em; text-transform: uppercase; }}
h1 {{ margin: 0; font-size: clamp(32px, 5vw, 56px); line-height: 1.1; }}
.summary {{ max-width: 900px; margin: 0; color: var(--muted); font-size: 18px; }}
.stats {{ display: flex; flex-wrap: wrap; gap: 12px; }}
.stat {{ padding: 14px 18px; border: 1px solid var(--border); border-radius: 14px; background: var(--panel); min-width: 140px; }}
.stat strong {{ display: block; font-size: 26px; color: var(--accent); }}
.stat span {{ color: var(--muted); font-size: 12px; }}
h2 {{ margin: 44px 0 18px; font-size: 24px; }}
.grid {{ display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); }}
.layer-card, .capability-card, .mini-card {{
  padding: 18px; border: 1px solid var(--border); border-radius: 16px; background: var(--panel);
}}
.layer-card h3, .capability-card h3 {{ margin: 10px 0 4px; font-size: 18px; }}
.card-top {{ display: flex; justify-content: space-between; gap: 8px; align-items: center; }}
.kind {{ color: var(--accent); font-size: 11px; text-transform: uppercase; letter-spacing: .1em; }}
.status {{ font-size: 11px; padding: 2px 8px; border-radius: 999px; border: 1px solid var(--border); color: var(--muted); }}
.status-stable {{ color: var(--green); border-color: #245c3f; }}
.status-optional {{ color: var(--yellow); border-color: #5f4a17; }}
.status-experimental, .status-beta {{ color: var(--accent-2); border-color: #4c3b7a; }}
.muted {{ color: var(--muted); font-size: 13px; }}
.tags {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }}
.tag {{ font-size: 11px; padding: 2px 8px; border-radius: 999px; background: #172338; color: #a9c3ea; border: 1px solid #263a59; }}
.entrypoints {{ margin: 10px 0 0; padding-left: 18px; color: var(--muted); }}
.notes {{ margin: 10px 0 0; color: var(--yellow); font-size: 13px; }}
.filters {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 16px; }}
input, select {{
  background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
  border-radius: 10px; padding: 10px 12px; font: inherit;
}}
input {{ min-width: 240px; flex: 1; }}
table {{ width: 100%; border-collapse: collapse; background: var(--panel); border: 1px solid var(--border); border-radius: 16px; overflow: hidden; }}
th, td {{ padding: 10px 14px; text-align: left; border-bottom: 1px solid var(--border); vertical-align: top; }}
th {{ color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .08em; }}
tr:last-child td {{ border-bottom: 0; }}
.method {{ display: inline-block; min-width: 58px; text-align: center; padding: 2px 8px; border-radius: 6px; font-size: 11px; font-weight: 700; }}
.method-get {{ color: #86efac; background: #123323; }}
.method-post {{ color: #93c5fd; background: #12283f; }}
.mini-card {{ display: grid; gap: 6px; }}
.mini-card p {{ margin: 0; }}
.mini-card code {{ color: var(--accent); overflow-wrap: anywhere; }}
.footer {{ margin-top: 56px; color: var(--muted); font-size: 12px; }}
[hidden] {{ display: none !important; }}
@media (max-width: 640px) {{
  .wrap {{ padding: 28px 14px 56px; }}
  table {{ display: block; overflow-x: auto; }}
}}
</style>
</head>
<body>
<main class="wrap">
  <section class="hero">
    <div class="eyebrow">infra · capability catalog</div>
    <h1>{_e(catalog["project"]["title"])}</h1>
    <p class="summary">{_e(catalog["project"]["summary"])}</p>
    <div class="stats">
      <div class="stat"><strong>{layer_count}</strong><span>层 / Layers</span></div>
      <div class="stat"><strong>{capability_count}</strong><span>能力 / Capabilities</span></div>
      <div class="stat"><strong>{endpoint_count}</strong><span>API 端点 / Endpoints</span></div>
      <div class="stat"><strong>{_e(catalog["project"]["version"])}</strong><span>版本 / Version</span></div>
    </div>
    <p class="muted">{_e(catalog["project"]["positioning"])}</p>
    <p class="muted">仓库：<a href="{_e(catalog["project"]["repository"])}">{_e(catalog["project"]["repository"])}</a></p>
  </section>

  <h2>分层</h2>
  <div class="grid">{_layer_cards(catalog)}</div>

  <h2>能力</h2>
  <div class="filters">
    <input id="search" placeholder="搜索能力、模块、entrypoint、标签…" autocomplete="off">
    <select id="layer-filter"><option value="">全部层</option>{layer_options}</select>
    <select id="kind-filter"><option value="">全部类型</option>{kind_options}</select>
  </div>
  <div class="grid" id="capability-grid">{_capability_cards(catalog)}</div>

  <h2>API</h2>
  <p class="muted">Base：<code>{_e(catalog["api"]["base_path"])}</code> · 鉴权：<code>{_e(catalog["api"]["auth"])}</code></p>
  <table>
    <thead><tr><th>Method</th><th>Path</th><th>说明</th></tr></thead>
    <tbody>{_endpoint_rows(catalog)}</tbody>
  </table>

  <h2>命令</h2>
  <table>
    <thead><tr><th>用途</th><th>命令</th><th>层</th></tr></thead>
    <tbody>{_command_rows(catalog)}</tbody>
  </table>

  <h2>包</h2>
  <div class="grid">{_package_cards(catalog)}</div>

  <h2>视频模板</h2>
  <div class="grid">{_video_cards(catalog)}</div>

  <p class="footer">由 <code>python -m infra.catalog</code> 生成；请修改 <code>packages/infra-catalog/src/infra/catalog/project.json</code>，不要直接编辑本文件。<br>
  机器可读：<a href="catalog.json">catalog.json</a> · <a href="catalog.min.json">catalog.min.json</a> · <a href="llms.txt">llms.txt</a></p>
</main>
<script>
(function () {{
  var search = document.getElementById('search');
  var layer = document.getElementById('layer-filter');
  var kind = document.getElementById('kind-filter');
  var cards = Array.prototype.slice.call(document.querySelectorAll('.capability-card'));
  function apply() {{
    var q = (search.value || '').trim().toLowerCase();
    var l = layer.value;
    var k = kind.value;
    cards.forEach(function (card) {{
      var match = (!q || card.dataset.search.indexOf(q) !== -1)
        && (!l || card.dataset.layer === l)
        && (!k || card.dataset.kind === k);
      card.hidden = !match;
    }});
  }}
  search.addEventListener('input', apply);
  layer.addEventListener('change', apply);
  kind.addEventListener('change', apply);
}})();
</script>
</body>
</html>
"""


def render_min_json(catalog: dict[str, Any]) -> str:
    """精简目录：只保留挑选能力需要的字段，便于 jq / grep 与低 token 读取。"""
    project = catalog["project"]
    layer_keys = ("id", "title", "runtime", "install", "run")
    capability_keys = (
        "id",
        "layer",
        "title",
        "kind",
        "summary",
        "when_to_use",
        "entrypoints",
        "tags",
        "status",
    )
    command_keys = ("id", "label", "command", "layer")
    payload = {
        "schema_version": catalog["schema_version"],
        "project": {key: project[key] for key in ("name", "title", "version") if key in project},
        "api": {"base_path": catalog["api"]["base_path"], "auth": catalog["api"]["auth"]},
        "layers": [
            {key: layer[key] for key in layer_keys if layer.get(key)}
            for layer in catalog["layers"]
        ],
        "capabilities": [
            {key: capability[key] for key in capability_keys if capability.get(key)}
            for capability in catalog["capabilities"]
        ],
        "commands": [
            {key: command[key] for key in command_keys if command.get(key)}
            for command in catalog["commands"]
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def render_llms_txt(catalog: dict[str, Any]) -> str:
    """按 llmstxt.org 约定生成 AI 入口：H1 + 摘要 + 分层能力列表。"""
    project = catalog["project"]
    api = catalog["api"]
    lines = [
        f"# {project['title']}（{project['name']}）",
        "",
        f"> {project['summary']}",
        "",
        f"- 版本：{project['version']}",
        f"- 仓库：{project['repository']}",
        f"- 定位：{project['positioning']}",
        "- 机器可读：`catalog.json`（全量）、`catalog.min.json`（精简）、`openapi.json`（HTTP 契约）",
        f"- 服务：`{api['base_path']}`；鉴权：{api['auth']}",
        "",
    ]

    for layer in catalog["layers"]:
        capabilities = [cap for cap in catalog["capabilities"] if cap["layer"] == layer["id"]]
        if not capabilities:
            continue
        lines.append(f"## {layer['title']}（{layer['id']}）")
        lines.append("")
        if layer.get("install"):
            lines.append(f"- 安装：`{layer['install']}`")
        if layer.get("run"):
            lines.append(f"- 运行：`{layer['run']}`")
        for cap in capabilities:
            line = (
                f"- [{cap['id']} · {cap['title']}](index.html#{_anchor(cap['id'])}): {cap['summary']}"
            )
            hints = []
            if cap.get("when_to_use"):
                hints.append(f"何时用：{cap['when_to_use'].rstrip('。')}")
            if cap.get("entrypoints"):
                hints.append(f"调用：`{cap['entrypoints'][0]}`")
            if hints:
                line += "（" + "；".join(hints) + "）"
            lines.append(line)
        lines.append("")

    lines.append("## 常用命令")
    lines.append("")
    for command in catalog["commands"]:
        lines.append(f"- {command['label']}：`{command['command']}`")
    lines.append("")

    lines.append("## 深入文档")
    lines.append("")
    lines.append("- [对外接口文档](../接口文档.md): API 约定、错误码、租约语义、下游接入示例")
    lines.append("- [技术调研与决策记录](../技术调研与决策记录.md): 平台接口调研与选型结论")
    lines.append("- [仓库 README](../../README.md): 安装、各包用法、发版流程")
    lines.append("")
    return "\n".join(lines)


def _clean_schema(schema: Any, components: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    """展开 $ref、去掉 pydantic 的 title，并把 X | None 收敛成 X。"""
    if not isinstance(schema, dict):
        return {}
    if depth > 8:
        return {"type": "object"}
    if "$ref" in schema:
        name = str(schema["$ref"]).rsplit("/", 1)[-1]
        target = components.get(name)
        if target is None:
            return {"type": "object"}
        return _clean_schema(target, components, depth + 1)

    if isinstance(schema.get("anyOf"), list):
        options = [item for item in schema["anyOf"] if item.get("type") != "null"]
        if len(options) == 1:
            return _clean_schema(options[0], components, depth + 1)

    result: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "title":
            continue
        if key == "properties" and isinstance(value, dict):
            result[key] = {
                name: _clean_schema(item, components, depth + 1) for name, item in value.items()
            }
        elif key == "items":
            result[key] = _clean_schema(value, components, depth + 1)
        elif key in {"anyOf", "oneOf", "allOf"} and isinstance(value, list):
            result[key] = [_clean_schema(item, components, depth + 1) for item in value]
        else:
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            result[key] = value
    return result


def _tool_name(method: str, path: str) -> str:
    """把路径压成 MCP 工具名，例如 /api/v1/pools/{pool}/acquire -> pools_acquire。"""
    parts = [part for part in path.strip("/").split("/") if part and not part.startswith("{")]
    if parts[:2] == ["api", "v1"]:
        parts = parts[2:]
    name = _TOOL_NAME_RE.sub("_", "_".join(parts or [method.lower()]))
    return name.strip("_")[:64]


def build_mcp_tools(catalog: dict[str, Any], openapi: dict[str, Any]) -> list[dict[str, Any]]:
    """从合并后的 OpenAPI 生成 MCP tool 定义；header 参数（如 X-API-Key）由服务端注入。"""
    components = openapi.get("components", {}).get("schemas", {})
    summaries = {
        (endpoint["method"], endpoint["path"]): endpoint.get("summary", "")
        for endpoint in catalog["api"].get("endpoints", [])
    }
    tools: list[dict[str, Any]] = []
    used: set[str] = set()

    for path in sorted(openapi.get("paths", {})):
        for method, spec in openapi["paths"][path].items():
            if method.lower() not in HTTP_METHODS:
                continue

            properties: dict[str, Any] = {}
            required: list[str] = []
            for param in spec.get("parameters", []):
                if param.get("in") not in {"path", "query"}:
                    continue
                schema = _clean_schema(param.get("schema", {}), components)
                if param.get("description"):
                    schema["description"] = param["description"]
                properties[param["name"]] = schema
                if param.get("required"):
                    required.append(param["name"])

            body = spec.get("requestBody") or {}
            body_schema = body.get("content", {}).get("application/json", {}).get("schema")
            if body_schema:
                cleaned = _clean_schema(body_schema, components)
                properties.update(cleaned.get("properties", {}))
                required.extend(cleaned.get("required", []))

            input_schema: dict[str, Any] = {"type": "object", "properties": properties}
            if required:
                input_schema["required"] = list(dict.fromkeys(required))

            name = _tool_name(method, path)
            base, index = name, 2
            while name in used:
                name = f"{base}_{index}"
                index += 1
            used.add(name)

            summary = summaries.get((method.upper(), path)) or spec.get("summary") or ""
            title = summary or f"{method.upper()} {path}"
            tools.append(
                {
                    "name": name,
                    "description": title,
                    "inputSchema": input_schema,
                    "annotations": {"title": title, "readOnlyHint": method.lower() == "get"},
                }
            )
    return tools


def render_mcp_tools(catalog: dict[str, Any], openapi: dict[str, Any]) -> str:
    """生成 MCP tool 定义文件；没有 OpenAPI 时调用方应跳过。"""
    project = catalog["project"]
    payload = {
        "schema_version": "1.0",
        "server": {
            "name": project["name"],
            "version": project["version"],
            "description": project["summary"],
            "base_path": catalog["api"]["base_path"],
            "auth": catalog["api"]["auth"],
        },
        "tools": build_mcp_tools(catalog, openapi),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _clean_html(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.splitlines()) + "\n"


def write_outputs(
    catalog: dict[str, Any],
    out_dir: str | Path,
    openapi: dict[str, Any] | None = None,
) -> list[Path]:
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    catalog_path = target / "catalog.json"
    catalog_path.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    written.append(catalog_path)

    min_path = target / "catalog.min.json"
    min_path.write_text(render_min_json(catalog), encoding="utf-8")
    written.append(min_path)

    llms_path = target / "llms.txt"
    llms_path.write_text(render_llms_txt(catalog), encoding="utf-8")
    written.append(llms_path)

    if openapi:
        openapi_path = target / "openapi.json"
        openapi_path.write_text(
            json.dumps(openapi, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        written.append(openapi_path)

        mcp_path = target / "mcp.json"
        mcp_path.write_text(render_mcp_tools(catalog, openapi), encoding="utf-8")
        written.append(mcp_path)

    html_path = target / "index.html"
    html_path.write_text(_clean_html(render_html(catalog)), encoding="utf-8")
    written.append(html_path)
    return written


def _expected_outputs(
    catalog: dict[str, Any],
    openapi: dict[str, Any] | None,
) -> dict[str, str]:
    outputs = {
        "catalog.json": json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        "catalog.min.json": render_min_json(catalog),
        "llms.txt": render_llms_txt(catalog),
        "index.html": _clean_html(render_html(catalog)),
    }
    if openapi:
        outputs["openapi.json"] = json.dumps(openapi, ensure_ascii=False, indent=2) + "\n"
        outputs["mcp.json"] = render_mcp_tools(catalog, openapi)
    return outputs


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="生成 infra 项目能力目录")
    parser.add_argument("--source", help="目录源 JSON；默认使用包内 project.json")
    parser.add_argument("--out-dir", default="docs/generated", help="输出目录")
    parser.add_argument("--openapi", type=Path, help="OpenAPI JSON；默认读取 <out-dir>/openapi.json")
    parser.add_argument("--no-openapi", action="store_true", help="不合并 OpenAPI")
    parser.add_argument("--check", action="store_true", help="只校验生成物是否最新")
    args = parser.parse_args(argv)

    catalog = load_catalog(args.source)
    validate_catalog(catalog)
    out_dir = Path(args.out_dir)
    openapi_path = args.openapi or (out_dir / "openapi.json")
    openapi = None if args.no_openapi else load_openapi(openapi_path)
    if openapi is None and not args.no_openapi:
        print(
            f"[catalog] 找不到 OpenAPI: {openapi_path}；用 --openapi 指定，或加 --no-openapi",
            file=sys.stderr,
        )
        return 1
    built = build_catalog(catalog, openapi)
    expected = _expected_outputs(built, openapi)

    if args.check:
        target = out_dir
        stale = [
            name
            for name, content in expected.items()
            if not (target / name).exists()
            or (target / name).read_text(encoding="utf-8") != content
        ]
        if stale:
            print(f"[catalog] 生成物已过期: {', '.join(stale)}", file=sys.stderr)
            print("[catalog] 运行 python -m infra.catalog 更新", file=sys.stderr)
            return 1
        print("[catalog] 生成物已是最新")
        return 0

    written = write_outputs(built, args.out_dir, openapi)
    for path in written:
        print(f"[catalog] 写入 {path}")
    return 0
