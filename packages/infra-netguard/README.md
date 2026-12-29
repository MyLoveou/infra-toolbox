# myloveou-infra-netguard

通用 IP 封禁基础能力：**来源快照 → 显式策略 → 目标产物 → 安全应用/回滚**。  
它不绑定 Anthropic，也不绑定 Nginx 之外的目标；Anthropic 官方爬虫清单只是随包附带的一个普通预设与配置样例。后续其他名单、其他消费方通过公开库、CLI 或 `Source` / `Renderer` / `Applier` 协议接入。

当前状态：自 **v0.6.0** 起随 `infra-bundle` 发布矩阵分发。工作区开发时可直接安装：

```powershell
pip install -e packages/infra-netguard
```

从 Release 安装：

```powershell
infra-bundle/scripts/install-infra.ps1 -Feature netguard -Version v0.6.0
```

包没有第三方依赖，要求 Python >= 3.11。

## 一键防御

内置预设 `anthropic-crawlers` 已配置好：

- 来源：官方 `https://claude.com/crawling/bots.json`（通用 `http-json` 解析）；
- 策略：只使用这份来源；
- 目标：写入 `/etc/nginx/conf.d/infra-netguard-anthropic-crawlers.conf`，返回 `403`。

要求：Linux、systemd 管理的 Nginx、Nginx 包含 `/etc/nginx/conf.d/*.conf`、Python 3.11+、root 权限。脚本会执行与手工 CLI 完全相同的 `fetch → plan → apply`，不会另写一套规则。

```bash
# 在工作区里，直接运行脚本（需要 root；建议先看差异）
sudo bash packages/infra-netguard/scripts/defend.sh --dry-run
sudo bash packages/infra-netguard/scripts/defend.sh --yes

# 已安装 CLI 后
sudo infra-netguard defend anthropic-crawlers --yes
sudo infra-netguard-defend --yes
```

- 不带 `--yes` 时会在应用前询问；非交互环境必须显式 `--yes`。
- `--dry-run` 只抓取并展示差异，不写 nginx 配置、不 reload。
- `--no-fetch` 使用上次快照，不联网。
- 首次应用前的真实旧配置会被备份；之后每次变更也会先备份。回滚：

```bash
sudo infra-netguard status --preset anthropic-crawlers
sudo infra-netguard rollback --preset anthropic-crawlers --target nginx-http
```

状态目录默认：root 为 `/var/lib/infra-netguard`，普通用户为系统状态目录；可用 `--home` 或 `INFRA_NETGUARD_HOME` 覆盖。

> 403 规则放在 `conf.d` 时会作用于该 Nginx 的全部站点（除非某个 server 自己定义了 access 规则）。只想作用于单个站点时，把预设里的目标输出改到该站点的 `include` 片段位置，或改用 451 方案。  
> 451 需要站点模板 include 生成的 server 片段，见下文。
>
> 403 使用 Nginx access 阶段；如果某个 location 用 `return` 直接结束请求，可能先于 access 阶段返回而不受 deny 影响。这类站点请把 include 放进相应 server/location，或改用 451 模式。

## 通用用法

配置是 TOML，路径必须是绝对路径。最小示例：

```toml
[sources.office-blocklist]
kind = "http-text"
url = "https://example.com/blocklist.txt"

[policies.public-web]
block_sources = ["office-blocklist"]
allow = ["203.0.113.7/32"]

[targets.nginx-http]
kind = "nginx"
response = 403
output = "/etc/nginx/conf.d/infra-netguard-public-web.conf"
```

```bash
infra-netguard --config netguard.toml fetch
infra-netguard --config netguard.toml plan public-web --target nginx-http
infra-netguard --config netguard.toml apply public-web --target nginx-http
infra-netguard --config netguard.toml status --json
infra-netguard --config netguard.toml rollback --target nginx-http
```

| 命令 | 行为 |
|---|---|
| `check` | 校验配置与已有快照（不联网） |
| `fetch [SOURCE...]` | 抓取来源；内容未变不动快照；空来源拒绝 |
| `plan POLICY --target TARGET` | 展示来源、差异和产物预览；不写系统 |
| `apply POLICY --target TARGET` | 本地快照 → 渲染 → guard → 备份 → 写文件 → `nginx -t` → `systemctl reload` |
| `defend [PRESET]` | 预设一键流程；默认 `anthropic-crawlers` |
| `status [--preset NAME]` | 查看快照、目标与已应用记录 |
| `rollback --target TARGET [--preset NAME]` | 恢复上一次应用前的文件并 reload |

`apply` 不会抓取新数据；`fetch` 不会写 nginx。两者可以分别放入定时任务。

### 内置来源

| `kind` | 输入 | 说明 |
|---|---|---|
| `static` | `cidrs = [...]` | 内联列表，不联网 |
| `http-text` | `url` | 每行一个 CIDR；支持 `#` 注释 |
| `http-json` | `url`、`list_path`、`fields` | 对象数组，从指定字段取 CIDR；只支持点分隔的简单路径，不是通用 JSONPath |

`http-json` 的 `fields` 按顺序尝试；对象缺少所有列出的字段会视为无效来源。`observed_at_path` 可选，用于记录上游时间。  
Anthropic 的预设就是：

```toml
[sources.anthropic-crawlers]
kind = "http-json"
url = "https://claude.com/crawling/bots.json"
list_path = "prefixes"
fields = ["ipv4Prefix", "ipv6Prefix"]
observed_at_path = "creationTime"
```

### 规则语义

- `allow > block > default allow`。
- `RuleSet.block` 是**有效拦截集**：已扣除 allow；渲染器只输出它，所以目标侧不需要再处理 allow 顺序。
- 不跨来源隐式合并；策略要逐个列出来源。
- IPv4 / IPv6 都支持；同族内合并相邻/包含网段。
- 不做 ASN 展开、DNS 解析、主机名解析。
- `guard`（默认 `max_added = 100`、`max_removed = 100`）只在已有应用记录时生效：新增/移除网段数超阈值需要 `--accept-change`。首次应用不触发 guard。
- 来源返回 0 个网段时 `fetch` 直接拒绝，避免静默清空规则。
- 引擎不静默过滤私网或过宽前缀；这些由来源与策略负责。

### 451 模式

配置目标为：

```toml
[targets.nginx-451]
kind = "nginx"
response = 451
http_output = "/etc/nginx/conf.d/infra-netguard-<name>-geo.conf"
server_output = "/etc/nginx/snippets/infra-netguard-<name>-return.inc"
```

`http_output` 定义 `geo` 变量，放 `http` 上下文；`server_output` 是 `if ($variable) { return 451; }`，需要站点模板在自己的 `server { ... }` 里 include。两段都由同一适配器备份、校验、应用与回滚。Nginx 参考目标按 systemd 管理，v1 不管理 Windows / 非 systemd 的 Nginx 服务。

## 作为库使用

请求路径匹配只需要规则模型：

```python
from infra.netguard import RuleSet

rules = RuleSet.from_cidrs(
    block=["203.0.113.0/24"],
    allow=["203.0.113.7/32"],
)

rules.decision("203.0.113.7")    # "allow"
rules.decision("203.0.113.8")    # "block"
rules.decision("198.51.100.1")   # "default"
```

其他组合方式：

- 来源：实现 `Source` 协议（`fetch() -> SourceSnapshot`），或使用 `infra.netguard.sources` 里的内置类/`build_source`。
- 策略：`infra.netguard.policy.resolve_policy(policy, snapshots)`。
- 渲染：实现 `Renderer` 协议（`render(rules, policy=..., target=..., options=...)`），或使用 `get_renderer("text" | "json" | "nginx")`。
- 应用：实现 `Applier` 协议（`apply(...)` / `rollback(target)`），或使用 `NginxApplier`。
- 性能相关：`RuleSet.decision()` 使用内存集合，不联网、不读盘。

v1 **不做**第三方适配器的 entry point 自动发现；要出现在 CLI 配置中，需要后续增加注册机制。Anthropic、云厂商清单等供应商数据只应出现在配置/预设，不应进入 Python 代码。

## 产物与状态

状态目录布局：

```text
<home>/
  snapshots/<source>/<sha256>.json     # 不可变快照
  snapshots/<source>/current.json      # 当前指针
  targets/<target>.json                # 上次成功应用记录
  backups/<target>/<时间>-<随机>/      # 供回滚的旧文件
  apply.lock                            # 跨进程互斥
```

一次 apply 的顺序：

1. 读取本地快照 → 解析策略 → 渲染产物；
2. 与上次记录比较，必要时触发 guard；
3. 获取锁；备份所有涉及的目标文件；
4. 原子写入新文件；
5. `nginx -t`；
6. `systemctl reload <service>`；
7. 写应用记录，删除上一版备份。

任一步失败：恢复旧文件或删除本次新建文件，清理本次备份，返回非零并保留旧应用记录。`nginx -t` 校验的是**完整 Nginx 配置**，因此运行前需确认生成文件已经被 include。

## 扩展边界与不做的事

- 不内置 Anthropic / 其他供应商的专用代码；Anthropic 只是 `presets/anthropic-crawlers.toml` 的配置。
- 不新造调度器：定时刷新用 systemd timer 或 `infra-schedule`。
- 不提供 HTTP 控制面、软件界面或远程 apply；管理入口是本机 CLI / SSH。
- 不处理 ASN、域名解析、GeoIP、默认拒绝（白名单）模式。
- 不修改站点模板或 Nginx 主配置；目标文件必须落在已存在目录，写入前拒绝符号链接与目录。
- 不支持非 Nginx 应用器；Cloudflare、ASGI 中间件、nftables 留给后续适配器。

## 开发与验证

```powershell
cd infra-toolbox
pip install -e packages/infra-netguard
ruff check packages
pytest -q tests
python -m build packages/infra-netguard --outdir dist
```

设计文档：[设计.md](../../docs/requirements/features/netguard/设计.md)；实现方案：[实现方案.md](../../docs/requirements/features/netguard/实现方案.md)。
