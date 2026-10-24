# myloveou-infra-novels

可选的小说工作流 CLI：通过 `infra-service` 搜索书名、选择候选、下载封面，并生成资料卡。

这个包不包含平台签名或抓取细节；它只消费 infra-service 的 HTTP API。

## 安装

```powershell
.\install-infra.ps1 -Feature novels -Version v0.4.0
```

或源码安装：

```bash
pip install -e packages/infra-novels
```

依赖：

```text
httpx
```

同时需要可用的 `infra-service`。

## 启动服务

脚本可以连接已运行的服务：

```bash
uvicorn infra.api.main:app --host 127.0.0.1 --port 8010
```

也可以由 CLI 自动拉起：

```bash
infra-novels --list 书单.txt --out 素材 --infra-dir D:\Project\infra
```

关闭自动启动：

```bash
infra-novels --list 书单.txt --out 素材 --no-start-service
```

远程服务：

```bash
infra-novels \
  --list 书单.txt \
  --out 素材 \
  --api-base http://127.0.0.1:8010/api/v1 \
  --no-start-service
```

## 使用

```bash
# 交互选择
infra-novels --list 书单.txt --out 素材

# 自动匹配
infra-novels --auto --list 书单.txt --out 素材

# 预览
infra-novels --dry-run --list 书单.txt --out 素材

# 从已有 JSON 重新生成
infra-novels --from-json 素材\小说元数据.json --out 素材

# 补全缺失的字数 / 状态
infra-novels --enrich 素材\小说元数据.json --out 素材
```

书单格式：

```text
# 注释
书名一
书名二
```

## 输出

```text
素材/
  小说元数据.json
  封面/
  封面索引.html
相关/
  书籍资料.md
  书籍链接.md
```

## 参数

| 参数 | 说明 |
|---|---|
| `--list` | 书名清单 |
| `--out` | 主题的 `素材/` 目录 |
| `--platform` | `qidian,fanqie,ciweimao` |
| `--auto` | 非交互自动匹配 |
| `--dry-run` | 只搜索，不写文件 |
| `--from-json` | 从已有元数据重新生成 |
| `--enrich` | 补全已有元数据 |
| `--api-base` | infra API，默认 `INFRA_API_URL` 或 `http://127.0.0.1:8010/api/v1` |
| `--api-key` | API Key，默认 `INFRA_API_KEY` |
| `--infra-dir` | 自动启动服务时的 infra 目录 |
| `--python` | 启动服务使用的 Python |
| `--start-service` / `--no-start-service` | 是否自动启动服务 |
| `--max` | 最多处理前 N 本 |

## 配置

```text
INFRA_API_URL=http://127.0.0.1:8010/api/v1
INFRA_API_KEY=...
INFRA_DIR=D:\Project\infra
```

## 边界

- 这是可选的业务工作流包，不属于 infra 核心。
- 平台搜索、签名、封面 URL 逻辑仍在 `infra-platforms` / `infra-service`。
- 自动匹配低于阈值时会返回 `needs_review`，不会强行选择。
- 封面下载只接受图片内容类型和已知图片魔数。
- 不负责视频合成，只生成素材与资料卡。
