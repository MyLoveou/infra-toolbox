# 项目事实基线

> 状态：**草稿，待确认**（2026-11-21 起草）。本仓此前没有该文件，内容来自本轮对话与代码现状。

## 一、这个仓是什么

`infra-toolbox` 是 infra 工作区的工具包仓，目前含七个 Python 包：
`system` / `catalog` / `release` / `novels` / `tools` / `schedule` / `netguard`。
七个都以 wheel 形式进 `infra-bundle` 的发布矩阵（`netguard` 自 v0.6.0 起）。

## 二、实现现状（已验证）

| 能力 | 现状 | 证据 |
|---|---|---|
| 外部工具清单 | 根仓 `tools.toml`，schema_version 1；当前只有 `comfyui`（planned），真装过的 `neiroha` / `neiroha-web` 已按用户要求连同 141 MB 安装物一并移除 | 根仓 `tools.toml` |
| 清单读取与校验 | `infra.tools.manifest`（Python）/ `domain/manifest.rs`（Rust），全量校验、错误一次报全 | `tests/test_tools.py`、`tests/domain.rs` |
| 状态与探活 | 进程/端口/安装态/托管态 | 同上 |
| 安装 | 下载 → 校验 `sha256`+`size` → staging 解压 → 原子替换；自动识别系统代理 | 真装 Neiroha 桌面 39.5 MB |
| 启动/停止 | `desktop-gui`：进程组隔离 + `taskkill /T /F`；`web-ui`：内置静态托管，停止即释放端口 | 实机 pid 拉起与停止 |
| CLI | Rust `infra-tools`：`list / status / install / run / stop / doctor / serve`；Python 版另有 `info / which / ui / app` | `cargo test`、`ruff` + `pytest` 87 passed |
| 本地 API | `server.rs`：`/api/tools`、install/start/stop/open/reveal/logs、独立端口 SSE、token + CORS | `tests/test_tools_server.py`（Python 版同契约） |
| 日志落盘 | `stdout/stderr` → `.tools/<id>/logs/<id>.log`，5 MB × 3 轮转，按 offset 增量读 | `tests/test_tools_logs.py` |
| 桌面窗口 | **Tauri 2 + Vue 3 + Rust 后端**，产物 5.07 MB、常驻约 40 MB，无 Python 进程 | `screenshots/v2-overview.png`、实机 |
| 图标 | 方向 A（接线端子）几何占位版已接入；ComfyUI 版待生成 | `assets/icon/source.png` |
| 网页面板 | `infra.tools.webui`，只读 `GET /api/state` | 保留为远程/agent 备选 |
| web-ui 静态托管（能力） | 解压目录当静态站点托管：`application/wasm`、`text/javascript`、COOP/COEP，`..` 拒绝 | `domain/webserver.rs` 单测 + 历史实机验证；当前清单无 `web-ui` 活跃条目 |
| 网络封禁基础能力 | `infra-netguard`：通用 CIDR / 策略 / 快照 / 渲染 / Nginx apply；Anthropic 仅为内置 TOML 预设；含 46 条新测试 | `tests/test_netguard_*.py`；生产 Nginx 1.24 隔离验证 403/451 |

## 三、v2 四个缺陷（均已修）

1. ~~启动应用会弹出控制台窗口~~ → 主进程 `windows_subsystem = "windows"`，v3 起连 sidecar 都没有。
2. ~~边框颜色与整体不符~~ → 颜色收敛成 token，边框只用 `--line*`。
3. ~~启动后看不到地址~~ → 地址块置顶，就绪时高亮，`/open` 直接开浏览器；`web-ui` 工具现在真的会给出地址。
4. ~~布局割裂~~ → 列表 + 详情两栏，日志进页签。

## 四、方向（待确认）

- 启动器是一个**桌面软件产品**，不是浏览器页面：打包后双击即用。
- 前端用 Vue 重写；后端保持 Python 单一实现，前端只经 HTTP 契约访问。
- 工具输出必须可追溯：落盘 + 窗口内实时查看。
- 图标自己设计，最终用本机 ComfyUI 生成，生成过程可复现。

## 五、约束

- 启动器代码仍属"我们的代码"平面：可以正常发版，但桌面产物是 exe，不进 wheel 矩阵，由 bundle 只转发下载与校验和。
- 不把任何第三方工具二进制打进 infra 的 Release（`redistribute = false`）。
- 本仓尚无 `docs/standards/`、`openspec/`；本能力按"无 openspec 仓"路径维护 `docs/requirements/features/<id>/`。

## 六、网络封禁基础能力（2026-12-29）

- 新增 `packages/infra-netguard`（零第三方依赖）：公共库 + CLI + 内置预设 + `scripts/defend.sh` + `infra-netguard-defend` 入口。
- 通用来源 / 策略 / 渲染 / 应用分层；Anthropic 仅出现在 TOML 预设/示例与文档，Python 源码不绑定供应商。
- Nginx 参考目标支持 403/451、备份、`nginx -t`、systemd reload、失败恢复、回滚与 guard；默认 403，451 需站点 include server 片段。
- 自 v0.6.0 起进入 `infra-bundle` 发版矩阵；v0.6.0 已发布（bundle 18 个附件，含 netguard wheel）。MyToolsWebSite 尚未接入；设计见 `docs/requirements/features/netguard/`。
