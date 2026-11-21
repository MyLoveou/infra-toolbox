# myloveou-infra-tools

外部工具清单（`tools.toml`）的只读检查器。

## 定位

infra 有两种资产，分属两个平面：

| 平面 | 是什么 | 在哪 |
|---|---|---|
| 包 / package | 我们写的库，能 `pip install` | 9 个成员仓，进 `versions.toml` 发布矩阵 |
| 工具 / tool | 别人写的完整应用，自带工作台 | 根仓 `tools.toml` + `.tools/` 安装目录 |

本包**只读**地处理第二个平面：告诉你清单里有什么、装没装、在哪、谁在消费它。

它不做的事，以及为什么：

- **不做安装/启动**（本阶段）。启动器的前提是清单可信、状态可查；先做这两件，再谈进程管理。
- **不做依赖求解、全局 PATH 注入、自动更新**。做了就变成第二个 scoop，维护成本失控。
- **不收录纯依赖**（ffmpeg 这类）。它们归系统依赖，由各包自己的 `doctor` 检查。
- **不收录别的工具内部已管理的后端**（例如 Neiroha 自己的 CosyVoice / GPT-SoVITS 启动器）。一个进程只能有一个管理者。

## 清单契约

清单在工作区根目录，由 `infra-tools` 从当前目录向上查找；也可用 `--manifest` 或
`INFRA_TOOLS_MANIFEST` 指定。

```toml
schema_version = 1
tools_root = ".tools"

[[tool]]
id = "neiroha"
title = "Neiroha 配音工作站"
kind = "desktop-gui"
status = "active"
version = "0.5.0"
license = "MIT"
redistribute = false
homepage = "https://github.com/Neiroha/Neiroha"
provides = ["tts.speech", "tts.voices", "dub.video"]
consumed_by = ["infra-audio"]
notes = "自由文本，写清使用前提与限制"

[tool.service]
port = 8976
health = "http://127.0.0.1:8976/health"
api_base = "http://127.0.0.1:8976/v1"
requires_api_key = false

[[tool.artifact]]
platform = "windows-x64"
url = "https://example.com/tool-windows-x64.zip"
archive = "zip"
size = 39480131
sha256 = "89d8cf50074f446852276c459b3c922cfa6f18380be84705233cf1fadb311543"
exe = "neiroha.exe"
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `schema_version` | 是 | 必须是 `1` |
| `tools_root` | 否 | 安装根目录，相对清单所在目录，默认 `.tools` |
| `tool[].id` | 是 | 小写标识，匹配 `[a-z0-9][a-z0-9._-]*`，全局唯一 |
| `tool[].title` | 是 | 展示名 |
| `tool[].kind` | 是 | `desktop-gui` / `web-ui` / `cli` / `service` |
| `tool[].status` | 否 | `active`（默认）或 `planned` |
| `tool[].version` | active 必填 | 已固定的上游版本；`planned` 可留空 |
| `tool[].license` | 是 | 上游许可证，决定能不能分发 |
| `tool[].redistribute` | 是 | 布尔值。本项目约定一律 `false`：只下载，不转存 |
| `tool[].provides` / `consumed_by` | 否 | 能力与消费者的对应关系，用来回答"谁提供、谁使用" |
| `tool.service.port` | 否 | 1–65535；有端口才能探活 |
| `tool.service.health` / `api_base` | 否 | 必须是 http(s) URL |
| `tool.artifact[].platform` | 是 | `family-arch`，例如 `windows-x64`、`macos-arm64`、`linux-x64` |
| `tool.artifact[].url` | 是 | 必须 `https://` |
| `tool.artifact[].archive` | 否 | `zip`（默认）/ `tar.gz` / `none` |
| `tool.artifact[].size` | 否 | 字节数，用于下载后的粗校验 |
| `tool.artifact[].sha256` | 建议 | 64 位小写十六进制；缺失时 `doctor` 报 warning，`install` 必须拒绝执行 |
| `tool.artifact[].exe` | 否 | 可执行文件名，在版本目录下递归定位，不假设压缩包内部层级 |

### 两种运行形态

| kind | 产物里有什么 | 启动器做什么 | 必填 |
|---|---|---|---|
| `desktop-gui` | 一个 `exe` | 拉起进程，日志落 `.tools/<id>/logs/` | `artifact[].exe` |
| `web-ui` | 静态目录（顶层 `index.html`） | 把版本目录当站点托管，给出地址并打开浏览器 | `service.port` + `service.ui_url` |

`web-ui` 不写 `exe`（写了 `doctor` 报 error）。托管时按扩展名给 MIME：`.wasm` → `application/wasm`，
`.js`/`.mjs` → `text/javascript`；同时发 `Cross-Origin-Opener-Policy: same-origin` 与
`Cross-Origin-Embedder-Policy: require-corp`，否则 wasm 多线程和 OPFS 用不了。路径里的 `..` 一律 404。

同一产品可以分两条登记（桌面 + Web 各一条），但只登记真正要管理的那一份；不完整的副本不进清单。

## 命令

```bash
infra-tools list                 # 清单里有什么、装没装
infra-tools info neiroha         # 完整信息 + 服务是否在监听
infra-tools which neiroha        # 可执行文件绝对路径（给其他包和 agent 用）
infra-tools doctor               # 校验清单与本机安装状态
infra-tools doctor --strict      # warning 也当失败，给 CI 用

infra-tools install neiroha      # 下载 → 校验 sha256/size → 解压到版本目录
infra-tools run neiroha          # 启动，写 pid 到 .tools/neiroha/.run.json
infra-tools status neiroha       # 进程与端口状态
infra-tools stop neiroha         # 结束进程树

infra-tools app                  # 桌面启动器（原生窗口）
infra-tools ui                   # 网页面板（只读，备选）
```

### 安装与启动的行为

- 安装是**要么完成、要么不留痕**：先落 `staging` 目录，校验通过后再整体替换版本目录，失败只清 staging。
- `status` 的 `active` 才允许安装；`planned` 和缺 `sha256` 一律拒绝，不猜。
- 解压拒绝绝对路径与 `../` 逃逸。
- 启动用进程组隔离，停止用 `taskkill /T /F`（Windows）或 `killpg`（POSIX）杀整棵树。
- 运行状态写在 `<tools_root>/<id>/.run.json`，和版本目录平级，所以升级/回滚不会丢掉"它在跑"。
- `run --supervise` 会把进程放进 `KILL_ON_JOB_CLOSE` 的 Job Object；不加则在启动器退出后工具继续运行。

### 桌面启动器

`infra-tools app` 打开原生窗口（tkinter，无额外运行时），每个工具一张卡：安装 / 启动 / 停止 / 打开目录 / 主页，
底部是操作日志，状态每秒刷新。窗口只做展示和转发，安装与进程管理全部调用同一份 `infra.tools` 实现，
所以 CLI 和窗口不会有两套行为。

全局可选项：`--manifest PATH`、`--json`。

## 退出码

| 码 | 含义 |
|---|---|
| `0` | 成功 |
| `1` | 运行时问题：未安装、未知工具、文件缺失 |
| `2` | 用法错误（argparse） |
| `3` | 清单无效或 `doctor` 发现 error |

## JSON 输出

所有命令都支持 `--json`，结构稳定：顶层带 `schema_version`，`list` 返回
`tools[]`，`info` 返回单个 `tool`，`which` 返回 `{id, version, path}`，
`doctor` 返回 `findings[]` 与 `summary`。

```json
{
  "schema_version": "1.0",
  "platform": "windows-x64",
  "manifest": "D:/Project/infra/tools.toml",
  "tools": [
    {
      "id": "neiroha",
      "status": "active",
      "installed": false,
      "install_dir": "D:/Project/infra/.tools/neiroha/0.5.0",
      "executable": null
    }
  ]
}
```

## 目录布局

```
<tools_root>/<id>/<version>/
```

版本是路径的一段，所以同一个工具的多个版本可以并存；升级等于新增一个版本目录，
回滚等于把清单里的 `version` 改回去。安装物不入库（根仓 `.gitignore` 已排除 `/.tools/`）。

## 下一步

已经能装、能起、能停、能看状态。还缺的：

1. **多版本并存时的切换**：目录已按版本分开，但清单只 pin 一个版本；要同时装两个版本需要 `--version` 覆盖。
2. **启动器常驻**：目前不驻留托盘、不开机自启，关窗即退出（工具进程保留）。
3. **端口冲突**：清单声明了端口，但启动时只检测不避让；上游把端口写死时无解。
4. **GUI 壳更换**：窗口是 tkinter；换成 Tauri 时只需换前端，`/api/state` 与 CLI 契约不变。
