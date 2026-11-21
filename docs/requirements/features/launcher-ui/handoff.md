# handoff · launcher-ui

## 状态（2026-11-21）

| 阶段 | 状态 |
|---|---|
| L1 需求 / L2 设计 / L3 实现方案 | 已写，设计已拍板（Tauri 2 / 图标 A / 每次打开） |
| P1 日志（`logs.py`） | 完成，含增量、轮转、清空测试 |
| P2 进程输出重定向 | 完成，`RunState.log_path` 落盘 |
| P3 健康轮询（`health.py`） | 完成，退避序列可断言 |
| P4 本地 API（`server.py` + `serve`） | 完成，10 条路由/鉴权/SSE 测试 |
| P5 清单 `ui_url` 校验 | 完成，外网地址被拒 |
| P6–P9 Vue 界面 + Tauri 工程 | **完成**：`src-tauri/target/release/infra-launcher.exe`（3.4 MB / 常驻 27 MB），sidecar 无窗口启动 |
| P10 图标 | 几何绘制的占位版已生成并接入窗口图标；ComfyUI 版待补 |
| P11 组合验收 | 界面与窗口已确认（`screenshots/launcher-window.png`）；自动打开仅单测覆盖，未用真实 web-ui 工具跑过 |

| V 阶段 | 状态 |
|---|---|
| v2 界面（列表 + 详情、token、地址块、/open） | **完成**，`screenshots/v2-overview.png`、`screenshots/v2-log.png` |
| v2 无控制台 | **完成**：GUI 子系统 + `pythonw` sidecar；任务管理器里只有 exe 与无窗口 pythonw |
| v2 无边框 + 自绘标题栏 | **完成**：拖拽区、双击最大化、三按钮；圆角改用透明窗口 + CSS 12px（DWM 对 `WS_POPUP` 不生效） |
| v2 SSE | **完成**：`src/lib/events.ts` 用 fetch 流订阅事件；Rust 侧改为独立事件端口（tiny_http 会缓冲长连接，SSE 走原生 TCP） |
| v3 Rust 后端 | **完成**：清单/安装/日志/进程/状态/API 全部 Rust 实现，窗口内起服务，不再有 Python 进程 |
| v3 web-ui 静态托管（能力） | **完成并保留**；原先登记的 `neiroha-web` 条目已按用户要求撤掉（下载物一并删除），能力留给将来的 web-ui 工具 |

## v3 验证记录

- `cargo test`：8 条领域测试 + 5 条 lib 单测（静态站点 MIME/路径、代理解析）通过。
- Rust CLI 对真实清单：`list` / `status` / `doctor` 输出正确。
- Rust API：无 token 401；`/api/tools` 返回 3 个工具；`/api/tools/neiroha/logs` 返回 128 行、offset 8552；`/open` 无地址返回 400。
- SSE：独立端口收到 `HTTP/1.1 200` + `: connected` + `data: {"type":"started",...}`。
- 进程：启动后 `pythonw/python` 中无 `infra.tools` 进程；exe 5.07 MB，常驻 40 MB。
- Web 托管：`start` → `http://127.0.0.1:8977/` 200、`main.dart.wasm` 返回 `application/wasm`、`.mjs` 返回 `text/javascript`、带 COOP/COEP；`/../tools.toml` 404；`stop` 后端口立刻可重新绑定。
- 安装：18.5 MB 的 Web 包走系统代理 2.4 s 完成（直连只有几 KB/s）；该条目与下载物后来已一并移除。
- 截图（历史证据，条目已撤）：`screenshots/v3-web-workbench.png`（托管中 + 已就绪）、`screenshots/v3-web-workbench-page.png`（浏览器里跑起来的工作台）、`screenshots/v3-desktop-no-address.png`（桌面版文案）。

## v3 未移植

- `--supervise` / Job Object（窗口不用；停止走 `taskkill /T`）。
- CLI 的 `which` / `info` / `ui` 子命令与 `--json` 输出。

## 本轮验证记录

- `ruff` 通过；`pytest` 48 条（tools 相关）通过。
- `vue-tsc` 通过；`vite build` 产出 83 KB JS / 10.7 KB CSS。
- 截图：概览页与日志页（headless Edge 渲染同一份 dist，避免窗口被其他程序遮挡）。

## 日志面板发现的问题（Neiroha 起不来的真因）

`.tools/neiroha/logs/neiroha.log` 里是：

```
PathAccessException: Creation failed, path = 'C:\Users\cwt\AppData\Roaming\com.neiroha'
(OS Error: errno = 5)
  at PathProviderWindows._createApplicationSubdirectory
  at PathService._init (package:neiroha/data/storage/path_service.dart:50)
```

同一 shell 能创建该目录，Neiroha 却不能——是它被环境里的安全策略拦了（或 CFA/杀软），
不是启动器的问题。预创建目录后重试仍失败，说明拦的不是"目录不存在"。
这条结论来自日志面板本身，属于 v2 的直接收益。

- `ruff check packages/infra-tools tests` 通过。
- `pytest`：49 条 tools 相关测试通过（logs/health/server/install/manifest）。
- `vue-tsc --noEmit` 通过；`vite build` 产出 76 KB JS + 5.8 KB CSS。
- headless Edge 截图：两张卡片、状态徽标、运行态与按钮可用性正确渲染。
- 发现并修复：`status` 运行时长按本地时区解析导致 +8 小时偏差（改用 `calendar.timegm`）。
- 发现并修复：UI 跨域被浏览器拦截（Tauri 窗口 origin 同样跨域），服务端补 CORS + `OPTIONS`。

## 环境坑（下次直接用）

1. **pnpm 11 拒绝执行 esbuild 的构建脚本**，`pnpm build` 会在依赖检查阶段失败。
   绕过方式是直接调 node：`node node_modules/vite/bin/vite.js build`、
   `node node_modules/vue-tsc/bin/vue-tsc.js --noEmit`。
   `pnpm-workspace.yaml` 里的 `onlyBuiltDependencies` 在当前版本未生效，待后续确认。
2. **Rust 官方源在本机无进度**（rustup-init 卡住 25 分钟）。改用镜像：
   `RUSTUP_DIST_SERVER=https://rsproxy.cn` + `RUSTUP_UPDATE_ROOT=https://rsproxy.cn/rustup`，
   再 `rustup toolchain install stable --profile minimal`。
3. Tauri 的 `beforeDevCommand` / `beforeBuildCommand` 暂设为空，避免触发 pnpm 的依赖检查；
   前端需先手工 `vite build` 出 `dist/`。
4. **crates.io 在本机同样拉不动**，已配置 `~/.cargo/config.toml` 指向 `rsproxy.cn`。
   配好后首次构建 59 秒完成。
5. sidecar 必须用 `pythonw` + `CREATE_NO_WINDOW` 启动，否则会弹一个控制台窗口压在应用上。
   （v3 起不再有 sidecar，此条保留给 Python 版 CLI。）
6. 应用被强杀（任务管理器）时 sidecar 会残留；正常关窗会一起退出。
7. **ureq 不读系统代理**：本机 WinINET 里配了 `127.0.0.1:7890`，浏览器/curl 自动走，Rust 直连
   GitHub 只有几 KB/s（18 MB 要十几分钟）。`install.rs` 现在先读 `HTTPS_PROXY` 等环境变量，
   再读注册表里的 `ProxyEnable`/`ProxyServer`；同一个包 2.4 秒装完。
8. **Tauri 无边框窗口截不到图**时用 WebView2 调试端口：启动前设
   `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9222`，
   再用 CDP `Runtime.evaluate` 点选 + `Page.captureScreenshot` 截图；游戏全屏抢前台时这套仍可用。
9. **PowerShell 文本 cmdlet 会按 GBK 读 UTF-8 源码**，改 `.vue`/`.rs` 一律用编辑工具或
   `[System.IO.File]::ReadAllText(path, [Text.Encoding]::UTF8)`。

## 下一步

1. 桌面版 Neiroha 仍因 `%APPDATA%` 权限拦不起窗口——需要用户侧改安全策略/杀软白名单；
   Web 版（`neiroha-web`）现在可以用了。
2. ComfyUI 版图标：按 `assets/icon/prompt.md` 出图并替换 `source.png`，重跑 `make_icon.py`。
3. Rust CLI 补 `which` / `info` / `--json`，然后退役 Python 包 `myloveou-infra-tools`。
