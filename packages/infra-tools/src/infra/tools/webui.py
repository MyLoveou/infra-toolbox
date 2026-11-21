"""infra-tools 的本地只读面板。

页面只消费 /api/state 的 JSON，不直接读磁盘、也不启动任何进程；以后换成
Tauri 外壳时，同一份接口继续可用。
"""

from __future__ import annotations

import json
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .manifest import Manifest
from .platforms import current_platform
from .state import snapshot

PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>infra · tools</title>
<style>
:root{color-scheme:dark;--bg:#080b12;--panel:#101725;--panel2:#151f31;--text:#e8eefc;--muted:#8fa0bd;--border:#243149;--accent:#60a5fa;--green:#4ade80;--yellow:#fbbf24;--red:#f87171}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(circle at 10% 0%,#14233d 0%,var(--bg) 42%);color:var(--text);
font:14px/1.6 ui-sans-serif,system-ui,'Noto Sans SC','PingFang SC','Microsoft YaHei',sans-serif}
code{font-family:ui-monospace,Consolas,monospace;font-size:.86em}
.wrap{max-width:1080px;margin:0 auto;padding:36px 22px 64px}
header{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:26px}
h1{margin:0;font-size:24px;letter-spacing:.01em}
.eyebrow{color:var(--accent);font-size:11px;letter-spacing:.16em;text-transform:uppercase}
.sub{color:var(--muted);font-size:12px;margin-top:4px}
.stats{display:flex;gap:10px;flex-wrap:wrap}
.chip{padding:6px 12px;border:1px solid var(--border);border-radius:999px;background:var(--panel);font-size:12px;color:var(--muted)}
.chip b{color:var(--text);font-weight:600}
.grid{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(330px,1fr))}
.card{background:var(--panel);border:1px solid var(--border);border-radius:16px;padding:18px;display:grid;gap:12px}
.card.dim{opacity:.78}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
.name{margin:0;font-size:17px;font-weight:600}
.id{color:var(--muted);font-size:12px;margin-top:2px}
.badges{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}
.badge{font-size:11px;padding:2px 8px;border-radius:999px;border:1px solid var(--border);color:var(--muted);white-space:nowrap}
.badge.ok{color:var(--green);border-color:#245c3f}
.badge.warn{color:var(--yellow);border-color:#5f4a17}
.kv{display:grid;grid-template-columns:auto minmax(0,1fr);gap:5px 12px;font-size:12.5px}
.kv dt{color:var(--muted)}
.kv dd{margin:0;overflow-wrap:anywhere}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:7px;background:#3a4763;vertical-align:1px}
.dot.on{background:var(--green);box-shadow:0 0 8px rgba(74,222,128,.65)}
.actions{display:flex;gap:8px;flex-wrap:wrap}
button,a.btn{font:inherit;font-size:12px;padding:6px 12px;border-radius:9px;border:1px solid var(--border);
background:var(--panel2);color:var(--text);cursor:pointer;text-decoration:none;line-height:1.4}
a.btn.primary{border-color:#2b4a75;color:var(--accent)}
button:disabled{opacity:.42;cursor:not-allowed}
.note{color:var(--muted);font-size:12px}
.findings{margin-top:26px;background:var(--panel);border:1px solid var(--border);border-radius:16px;padding:16px 18px}
.findings h2{margin:0 0 8px;font-size:12px;color:var(--muted);font-weight:600;letter-spacing:.08em;text-transform:uppercase}
.f{display:grid;grid-template-columns:60px 104px 1fr;gap:10px;padding:5px 0;border-top:1px solid rgba(36,49,73,.55);font-size:12.5px}
.f:first-of-type{border-top:0}
.lv{font-weight:600}
.lv.ok{color:var(--green)}.lv.warn{color:var(--yellow)}.lv.error{color:var(--red)}.lv.info{color:var(--accent)}
.empty{color:var(--muted);margin:0}
footer{margin-top:30px;color:var(--muted);font-size:12px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
</style>
</head>
<body>
<main class="wrap">
  <header>
    <div>
      <div class="eyebrow">infra · tools launcher</div>
      <h1>外部工具</h1>
      <div class="sub" id="sub">载入中…</div>
    </div>
    <div class="stats">
      <span class="chip">platform <b id="chip-platform">-</b></span>
      <span class="chip"><b id="chip-summary">-</b></span>
      <span class="chip"><b id="chip-time">-</b></span>
    </div>
  </header>
  <div class="grid" id="grid"></div>
  <section class="findings">
    <h2>doctor findings</h2>
    <div id="findings"></div>
  </section>
  <footer>
    <span><code id="manifest">-</code></span>
    <span>只读面板 · install / run / stop 尚未实现</span>
  </footer>
</main>
<script>
const REFRESH_MS = 3000;
const ESC = {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'};
const esc = value => String(value === null || value === undefined ? '' : value)
  .replace(/[&<>"']/g, ch => ESC[ch]);

function badge(text, kind) {
  return '<span class="badge ' + (kind || '') + '">' + esc(text) + '</span>';
}

function row(label, value) {
  return '<dt>' + esc(label) + '</dt><dd>' + value + '</dd>';
}

function card(tool) {
  const svc = tool.service || {};
  const art = tool.artifact;
  const state = [];
  state.push(badge(tool.kind));
  state.push(badge(tool.status, tool.status === 'active' ? 'ok' : 'warn'));
  state.push(tool.installed ? badge('installed', 'ok') : badge('not installed', 'warn'));
  state.push(art && art.sha256 ? badge('pinned', 'ok') : badge('unpinned', 'warn'));

  const service = svc.port
    ? '<span class="dot ' + (tool.service_running ? 'on' : '') + '"></span>127.0.0.1:' + esc(svc.port)
    : esc('—');

  const artifact = art
    ? esc(art.archive) + ' · ' + (art.size / 1024 / 1024).toFixed(1) + ' MB · ' +
      esc(art.sha256 ? art.sha256.slice(0, 12) + '…' : 'sha256 未固定')
    : esc('当前平台无产物');

  const consumers = (tool.consumed_by || []).length ? esc(tool.consumed_by.join(', ')) : esc('—');
  const provides = (tool.provides || []).length ? esc(tool.provides.join(', ')) : esc('—');

  const actions = [];
  if (tool.homepage) {
    actions.push('<a class="btn primary" href="' + esc(tool.homepage) + '" target="_blank" rel="noopener">主页</a>');
  }
  actions.push('<button data-copy="' + esc(tool.install_dir) + '">复制安装路径</button>');
  actions.push('<button disabled title="run 尚未实现">启动</button>');

  const notes = tool.notes ? '<div class="note">' + esc(tool.notes) + '</div>' : '';

  return '<article class="card">' +
    '<div class="top"><div><h2 class="name">' + esc(tool.title) + '</h2>' +
    '<div class="id">' + esc(tool.id) + ' · v' + esc(tool.version || '—') + '</div></div>' +
    '<div class="badges">' + state.join('') + '</div></div>' +
    '<dl class="kv">' +
    row('许可', esc(tool.license) + (tool.redistribute ? '' : ' · 不随项目分发')) +
    row('服务', service) +
    row('产物', artifact) +
    row('提供', provides) +
    row('消费', consumers) +
    row('安装到', '<code>' + esc(tool.install_dir) + '</code>') +
    '</dl>' + notes +
    '<div class="actions">' + actions.join('') + '</div>' +
    '</article>';
}

function render(state) {
  document.getElementById('sub').textContent =
    state.tools.length + ' 个外部工具 · ' + state.platform;
  document.getElementById('chip-platform').textContent = state.platform;
  document.getElementById('chip-summary').textContent =
    state.summary.errors + ' error · ' + state.summary.warnings + ' warn';
  document.getElementById('chip-time').textContent = new Date().toLocaleTimeString('zh-CN');
  document.getElementById('manifest').textContent = state.manifest;

  document.getElementById('grid').innerHTML = state.tools.length
    ? state.tools.map(card).join('')
    : '<p class="empty">清单为空</p>';

  const findings = state.findings || [];
  document.getElementById('findings').innerHTML = findings.length
    ? findings.map(item =>
        '<div class="f"><span class="lv ' + esc(item.level) + '">' + esc(item.level) + '</span>' +
        '<span>' + esc(item.tool) + '</span><span>' + esc(item.message) + '</span></div>'
      ).join('')
    : '<p class="empty">无</p>';
}

async function refresh() {
  try {
    const response = await fetch('/api/state', {cache: 'no-store'});
    if (!response.ok) throw new Error('HTTP ' + response.status);
    render(await response.json());
  } catch (error) {
    document.getElementById('sub').textContent = '无法连接面板服务：' + error.message;
  }
}

document.addEventListener('click', event => {
  const target = event.target.closest('[data-copy]');
  if (!target) return;
  const text = target.getAttribute('data-copy');
  navigator.clipboard.writeText(text).then(() => {
    target.textContent = '已复制';
    setTimeout(() => { target.textContent = '复制安装路径'; }, 1200);
  });
});

refresh();
setInterval(refresh, REFRESH_MS);
</script>
</body>
</html>
"""


class PanelServer(ThreadingHTTPServer):
    """面板服务器：浏览器刷新/关闭造成的连接中断不算错误。"""

    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)


def build_handler(manifest: Manifest, platform_name: str) -> type[BaseHTTPRequestHandler]:
    """构造只读的请求处理器；状态每次请求现算，避免页面看到陈旧数据。"""

    class Handler(BaseHTTPRequestHandler):
        server_version = "infra-tools"
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(HTTPStatus.OK, "text/html; charset=utf-8", PAGE.encode("utf-8"))
            elif path == "/api/state":
                body = json.dumps(
                    snapshot(manifest, platform_name), ensure_ascii=False, indent=2
                ).encode("utf-8")
                self._send(HTTPStatus.OK, "application/json; charset=utf-8", body)
            elif path == "/health":
                self._send(HTTPStatus.OK, "application/json; charset=utf-8", b'{"status": "ok"}')
            elif path == "/favicon.ico":
                self._send(HTTPStatus.NO_CONTENT, "image/x-icon", b"")
            else:
                self._send(
                    HTTPStatus.NOT_FOUND,
                    "application/json; charset=utf-8",
                    b'{"error": "not found"}',
                )

        def _send(self, status: HTTPStatus, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


def serve(
    manifest: Manifest,
    host: str = "127.0.0.1",
    port: int = 8787,
    open_browser: bool = True,
) -> int:
    """启动面板并阻塞，直到进程被中断。"""
    platform_name = current_platform()
    server = PanelServer((host, port), build_handler(manifest, platform_name))
    url = f"http://{host}:{port}/"
    print(f"[tools] launcher on {url}", flush=True)
    print(f"[tools] manifest: {manifest.path}", flush=True)
    if open_browser:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[tools] stopped", flush=True)
    finally:
        server.server_close()
    return 0
