# 测试 · netguard

> 日期：2026-12-29  
> 范围：通用基础能力 + Nginx 参考目标 + Anthropic 配置/预设示例 + 一键防御。

## 映射

| 设计验收 | 切片 | 测试文件 | 期望 |
|---|---|---|---|
| 通用性：Python 源码无供应商逻辑 | 公共契约 | `test_netguard_config.py`、`test_netguard_sources.py` | Anthropic 仅以 `http-json` 配置与内置预设出现；来源类不认识供应商 |
| 只用库 | 模型 | `test_netguard_model.py` | `RuleSet.from_cidrs` / `decision` 不依赖 CLI、文件、网络 |
| 加来源不改代码 | 来源/CLI | `test_netguard_sources.py`、`test_netguard_cli.py` | 新增 `http-text` 配置只改 TOML 即可 fetch；伪 fetcher 无外网 |
| 规则正确性 | 模型 | `test_netguard_model.py` | IPv4/IPv6、合并、allow 优先、有效 block、差异、快照防篡改 |
| 典型配置与 guard | 配置 | `test_netguard_config.py` | 未知字段、错误引用、非法目标/来源路径与 guard 超限拒绝 |
| Nginx 403/451 产物 | 渲染 | `test_netguard_renderers.py` | text/json 规范化；403 只输出有效 deny；451 输出 geo + server 两段 |
| 安全 apply / 幂等 / 失败恢复 / 回滚 | 应用 | `test_netguard_apply.py` | 403/451、旧文件备份、校验失败恢复、reload 失败恢复、锁、旧备份清理 |
| CLI、guard、defend 闭环 | 组合根 | `test_netguard_cli.py` | fetch → plan → apply → status → rollback；非交互需 `--yes`；变更 guard；自定义预设一键、`--dry-run`、`--no-fetch`、`--preset` 状态/回滚 |
| 消费方代码级扩展 | 公共协议 | `test_netguard_adapters.py` | 自定义 Source / Renderer / Applier 经公开 API 组合，不改核心 |
| 一键脚本 | 脚本 | 手工 `bash -n`、`--help` | 语法通过，默认 `defend` 帮助正常；需要 root 的提示存在 |
| 构建 | 打包 | 手工 wheel + 全新 venv | wheel 内含预设；`infra-netguard`、`infra-netguard-defend` 入口存在；导入与预设加载正常 |

## 命令

```powershell
cd infra-toolbox
$env:PYTHONPATH = "packages/infra-netguard/src"
python -m ruff check packages
python -m ruff check tests/test_netguard_*.py
python -m pytest -q
python -m build packages/infra-netguard --outdir D:\Project\infra\.tools\netguard-dist --no-isolation
```

## 记录

| 项目 | 结果 | 证据 |
|---|---|---|
| 全仓测试 | **通过** | `python -m pytest -q` → `161 passed`（其中 netguard 46 条） |
| Lint | **通过** | `ruff check packages` 与新增测试文件均通过 |
| 真实来源抓取 | **通过** | `defend anthropic-crawlers --dry-run` 从 `claude.com/crawling/bots.json` 取到 15 个网段；`observed_at = 2026-12-19T23:26:35Z`；`current.json` 指针与摘要生成 |
| Nginx 语法 + 行为 | **通过** | 生产机 Nginx 1.24，使用隔离临时配置与独立高端口实测：基线 200、403 规则 403、451 规则 451；`nginx -t` 三套配置均 syntax ok；临时目录与测试进程已清理，未改动线上配置 |
| wheel | **通过** | 构建 `myloveou_infra_netguard-0.5.1-py3-none-any.whl`；全新 venv 安装后 `infra-netguard --version` 正常；预设 TOML 在 wheel 中；`infra-netguard-defend` 入口存在 |
| 一键脚本 | **通过（静态/帮助）** | `bash -n scripts/defend.sh` 通过；`bash scripts/defend.sh --help` 正常（源码回退路径） |

## 未覆盖（明确说明）

- **未在生产环境实际执行 apply（`systemctl reload nginx`）**：需要改动线上 Nginx，属于后续部署动作；当前以假 runner 的完整 apply/rollback 用例 + 真实 Nginx 隔离配置验证替代。  
  下一步实机验证命令：`sudo infra-netguard-defend --dry-run` → 确认差异 → `sudo infra-netguard-defend --yes`；出问题用 `sudo infra-netguard rollback --preset anthropic-crawlers --target nginx-http`。
- 未安装 systemd timer / 自动刷新任务；v1 不内置调度，交给 systemd timer 或 `infra-schedule`。
- 未做 Windows / 非 systemd Nginx 服务管理；设计明确不支持。  
- 未做 Cloudflare、ASGI 中间件、nftables 等其他目标；不在本次范围。
- v0.6.0 已随 `infra-bundle` 发布矩阵发布；发布流水线核对记录见下一节。

## 发布后核对（2026-12-29）

- 7 个仓的 `v0.6.0` Tag / Release 均已生成；`infra-toolbox` 7 个 wheel，`infra-bundle` 18 个附件（15 wheels + 2 安装脚本 + `SHA256SUMS`）。
- 18 个发布附件已下载；`SHA256SUMS` 的 17 条记录全部校验通过，含 `myloveou_infra_netguard-0.6.0-py3-none-any.whl`。
- `install-infra.ps1 -Feature netguard -Version v0.6.0` 在全新 venv 安装成功；已安装的 `infra-netguard 0.6.0` 可加载预设，`infra-netguard-defend --home <temp> --dry-run` 真实抓取 15 个网段（未 apply）。
- `myloveou-infra[netguard]==0.6.0` 在同一 venv 从本地 wheels 安装成功：meta / core / netguard 均为 0.6.0。
- 线上 `cwtao.top` 未执行 apply / reload，线上 Nginx 配置未改动。
