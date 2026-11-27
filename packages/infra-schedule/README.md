# myloveou-infra-schedule

定时任务的基础能力：**定义 → 到期判定 → 执行 → 状态与日志 → Windows 计划任务注册**。

只做"按节奏可靠地跑一次并留下痕迹"，不实现任何业务场景。备份什么、拉什么、多久一次，由各项目自己定义。

## 为什么需要它

Windows 自带计划任务能定时启动，但缺三件事：

1. **没有到期判定**：本机每天关机时，`SCHTASKS` 的"错过补跑"会在开机瞬间连跑多次；
   这里用 `last_success + interval` 做闸门，开机只补一次。
2. **没有状态**：跑没跑、成功没成功、上次多久前——查不到。这里落 `state/<name>.json`。
3. **没有防重入**：慢任务被下一次触发覆盖。这里用运行锁，第二次调用直接返回 75。

## 命令

```powershell
infra-schedule add --name website-backup --every 10d `
  --command "powershell -NoProfile -File D:\Project\MyToolsWebSite\my-tools-website\deploy\backup\pull.ps1" `
  --cwd D:\Project\MyToolsWebSite\my-tools-website --timeout 180 --description "网站数据拉取到本地"

infra-schedule install --name website-backup --at 12:30   # 登录 + 每日 12:30，错过补跑
infra-schedule list                                        # 一览：间隔/上次成功/下次到期/退出码
infra-schedule status --name website-backup [--json]
infra-schedule run --name website-backup [--force] [--dry-run]
infra-schedule uninstall --name website-backup
infra-schedule remove --name website-backup [--with-task]
```

## 语义

| 情形 | 行为 |
|---|---|
| 从未成功过 | 立即执行 |
| 距上次成功 < 间隔 | 跳过，退出 0，状态记 `last_skipped` |
| 上次未跑完（锁未过期） | 跳过，退出 75 |
| 子进程超时 | 终止，退出 124，状态记错误 |
| 子进程失败 | 透传退出码，不写 `last_success`（下次登录会重试） |

退出码约定：`0` 成功/跳过、`2` 配置或参数错误、`75` 正在运行、`124` 超时、`127` 无法启动、其他为子进程原值。

## 落盘位置

```
%LOCALAPPDATA%\infra\schedule\
  jobs\<name>.json     任务定义
  state\<name>.json    运行状态
  logs\<name>.log      追加日志（2 MB 轮转为 .log.1）
```

可用 `INFRA_SCHEDULE_ROOT` 覆盖（测试与多用户隔离用）。

## 各项目怎么接自己的场景

项目只需要提供一个"跑一次"的入口，然后注册任务即可。约定：

1. 入口是一个可执行文件或脚本，**成功返回 0，失败非 0**；
2. 自己决定间隔（`--every`）与超时（`--timeout`）；
3. 把过程写进自己的日志；`infra-schedule` 只记录退出码与最近成功时间；
4. 不做幂等假设——到期判定保证它不会被并发/重复调用。

示例（网站数据备份，业务侧实现）：

```powershell
# deploy\backup\pull.ps1：ssh 取 dump、同步媒体、写本地 restic 仓库、prune
# 失败时 exit 1
infra-schedule add --name website-backup --every 10d --command "powershell -NoProfile -File ...\pull.ps1"
infra-schedule install --name website-backup
```

## 无 Windows 计划任务的环境

`run` / `list` / `status` 跨平台可用；`install` / `uninstall` 只在 Windows 生效
（内部调用 `schtasks`）。Linux 上用 systemd timer 调用 `infra-schedule run --name <job>` 即可复用同一套到期判定与状态。
