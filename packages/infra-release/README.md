# myloveou-infra-release

跨项目的一键发布 CLI：按配置执行测试、构建、提交、推送、打 tag，并创建 GitHub Release。

## 安装

从 Release 安装：

```powershell
.\install-infra.ps1 -Feature release -Version v0.4.1
```

本地源码安装：

```bash
pip install -e packages/infra-release
```

## 配置

在项目根目录创建 `.infra-release.toml`：

```toml
[release]
tag_prefix = "v"
version_file = "VERSION"
test_commands = ["python -m pytest -q"]
build_commands = [
  "python -m build",
]
assets = [
  "dist/*.whl",
  "dist/*.tgz",
]
commit_message = "release: {tag}"

[git]
commit = true
push = true
tag = true
remote = "origin"
paths = [
  "VERSION",
  "CHANGELOG.md",
  "pyproject.toml",
]

[github]
release = true
generate_notes = true
draft = false
prerelease = false
```

`version_file` 内容应只有版本号，例如：

```text
1.2.3
```

`assets` 使用相对项目根目录的 glob。`git.paths` 必须显式配置，工具不会默认执行 `git add .`。

## 命令

```bash
infra-release plan
infra-release pack
infra-release ship --tag v1.2.3 --dry-run
infra-release ship --tag v1.2.3 --yes
```

- `plan`：只展示计划，不修改文件。
- `pack`：只执行构建命令并列出匹配到的资产。
- `ship`：默认只展示计划；必须加 `--yes` 才执行。
- `--dry-run`：完整展示 ship 计划，但不执行任何命令。
- `--skip-tests`：跳过 `test_commands`，仍执行构建。

## 执行顺序

```text
preflight
  → test_commands
  → build_commands
  → assets 校验
  → git add 指定路径
  → git commit
  → git push 当前分支
  → git tag
  → git push tag
  → GitHub Release
```

## 安全约束

- 已存在的本地 / 远程 tag 会直接报错，不会覆盖。
- 不执行 force push。
- 构建失败、资产为空、版本与 tag 不一致时立即停止。
- `git.commit` 为 true 但 `git.paths` 为空时拒绝执行。
- `git.commit=false` 且工作区有未提交改动时拒绝发布。
- `ship` 不加 `--yes` 不会执行。
- GitHub Release 优先使用 `gh`；没有 `gh` 时使用 `GITHUB_TOKEN` 或 `GH_TOKEN` 的 REST API。

## GitHub Release

工具会从 `origin`（可配置 `git.remote`）解析 GitHub `owner/repo`。

默认生成 release notes。需要自定义说明时设置：

```toml
[release]
notes = "本次发布包含……"
```

设置 `[github] release = false` 可只做构建、提交、推送和 tag，不创建 GitHub Release。

## 当前边界

- 目前只支持 GitHub Release，Gitea 需要单独适配。
- 不自动推断版本号，版本文件由项目自行维护。
- 不自动生成 checksum；可在 `build_commands` 中生成并加入 `assets`。
