"""命令行：check / fetch / plan / apply / defend / status / rollback。"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from dataclasses import dataclass

from infra.netguard._version import VERSION
from infra.netguard.applier import NginxApplier
from infra.netguard.config import (
    BUILTIN_PRESET,
    Config,
    PolicyConfig,
    SourceConfig,
    TargetConfig,
    load_config,
    load_preset,
)
from infra.netguard.config import make_source as _make_source
from infra.netguard.errors import ConfigError, GuardError, NetguardError, PolicyError
from infra.netguard.model import (
    ApplyRecord,
    CidrSet,
    RenderedArtifact,
    RuleDiff,
    RuleSet,
    SourceSnapshot,
)
from infra.netguard.policy import guard_violation, resolve_policy
from infra.netguard.renderers import get_renderer
from infra.netguard.store import Store, resolve_home

DEFAULT_CONFIG = "netguard.toml"
PREVIEW_LINES = 20
DIFF_LIMIT = 50


@dataclass(frozen=True)
class Prepared:
    policy: PolicyConfig
    target: TargetConfig
    rules: RuleSet
    artifact: RenderedArtifact
    snapshots: dict[str, SourceSnapshot]
    previous: ApplyRecord | None
    diff: RuleDiff
    violation: str | None


def _build_parser() -> argparse.ArgumentParser:
    home_only = argparse.ArgumentParser(add_help=False)
    home_only.add_argument("--home", default=argparse.SUPPRESS, help="状态根目录")
    common = argparse.ArgumentParser(add_help=False, parents=[home_only])
    common.add_argument(
        "--config", default=argparse.SUPPRESS, help=f"TOML 配置（默认 {DEFAULT_CONFIG}）"
    )
    parser = argparse.ArgumentParser(
        prog="infra-netguard",
        description="通用 IP 封禁基础能力：来源快照、策略解析、渲染与安全应用。",
        parents=[common],
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", parents=[common], help="校验配置与本地快照")
    check.set_defaults(handler=_cmd_check)

    fetch = sub.add_parser("fetch", parents=[common], help="抓取来源并生成快照")
    fetch.add_argument("sources", nargs="*", metavar="SOURCE", help="只抓取这些来源；默认全部")
    fetch.set_defaults(handler=_cmd_fetch)

    plan = sub.add_parser("plan", parents=[common], help="查看规则差异与产物预览")
    plan.add_argument("policy", help="策略名")
    plan.add_argument("--target", required=True, help="目标名")
    plan.set_defaults(handler=_cmd_plan)

    apply_parser = sub.add_parser("apply", parents=[common], help="安全应用规则")
    apply_parser.add_argument("policy", help="策略名")
    apply_parser.add_argument("--target", required=True, help="目标名")
    apply_parser.add_argument("--yes", action="store_true", help="非交互确认应用")
    apply_parser.add_argument("--accept-change", action="store_true", help="接受超出 guard 的变更")
    apply_parser.set_defaults(handler=_cmd_apply)

    defend = sub.add_parser("defend", parents=[home_only], help="按预设一键防御")
    defend.add_argument(
        "preset", nargs="?", default=BUILTIN_PRESET, help=f"预设名或 TOML 路径（默认 {BUILTIN_PRESET}）"
    )
    defend.add_argument("--policy", help="预设有多个策略时指定")
    defend.add_argument("--target", help="预设有多个目标时指定")
    defend.add_argument("--yes", action="store_true", help="非交互确认应用")
    defend.add_argument("--dry-run", action="store_true", help="只抓取与查看差异，不应用")
    defend.add_argument("--no-fetch", action="store_true", help="使用本地快照，不抓取")
    defend.add_argument("--accept-change", action="store_true", help="接受超出 guard 的变更")
    defend.set_defaults(handler=_cmd_defend)

    status = sub.add_parser("status", parents=[common], help="查看快照、目标与应用状态")
    status.add_argument("--json", dest="as_json", action="store_true", help="输出 JSON")
    status.add_argument("--preset", help="用预设里的目标列表查看状态")
    status.set_defaults(handler=_cmd_status)

    rollback = sub.add_parser("rollback", parents=[common], help="回滚目标的上一次应用")
    rollback.add_argument("--target", required=True, help="目标名")
    rollback.add_argument("--preset", help="用预设里的目标配置回滚")
    rollback.set_defaults(handler=_cmd_rollback)

    return parser


def _config_from_args(args: argparse.Namespace) -> Config:
    path = getattr(args, "config", None) or DEFAULT_CONFIG
    return load_config(path)


def _store_from_args(args: argparse.Namespace) -> Store:
    return Store(resolve_home(getattr(args, "home", None)))


def _config_or_preset(args: argparse.Namespace) -> Config:
    preset = getattr(args, "preset", None)
    config_path = getattr(args, "config", None)
    if preset:
        if config_path:
            raise ConfigError("--config 与 --preset 只能用一个")
        return load_preset(preset)
    return load_config(config_path or DEFAULT_CONFIG)


def _get_policy(config: Config, name: str) -> PolicyConfig:
    try:
        return config.policies[name]
    except KeyError as exc:
        available = ", ".join(sorted(config.policies)) or "无"
        raise ConfigError(f"策略不存在：{name}（可用：{available}）") from exc


def _get_target(config: Config, name: str) -> TargetConfig:
    try:
        return config.targets[name]
    except KeyError as exc:
        available = ", ".join(sorted(config.targets)) or "无"
        raise ConfigError(f"目标不存在：{name}（可用：{available}）") from exc


def _resolve_single(config: Config, value: str | None, kind: str) -> str:
    if value:
        return value
    items = config.policies if kind == "policy" else config.targets
    if len(items) == 1:
        return next(iter(items))
    available = ", ".join(sorted(items)) or "无"
    raise ConfigError(f"预设没有唯一的{kind}，请用 --{kind} 指定（可用：{available}）")


def _load_snapshots(policy: PolicyConfig, store: Store) -> dict[str, SourceSnapshot]:
    snapshots: dict[str, SourceSnapshot] = {}
    for name in policy.block_sources:
        snapshot = store.load_snapshot(name)
        if snapshot is None:
            raise PolicyError(f"缺少来源快照：{name}，先运行 fetch")
        snapshots[name] = snapshot
    return snapshots


def _prepare(
    config: Config,
    policy: PolicyConfig,
    target: TargetConfig,
    store: Store,
    snapshots: dict[str, SourceSnapshot],
) -> Prepared:
    rules = resolve_policy(policy, snapshots)
    renderer = get_renderer(target.kind)
    artifact = renderer.render(
        rules,
        policy=policy.name,
        target=target.name,
        options={"response": target.response},
    )
    previous = store.load_record(target.name)
    previous_rules = (
        RuleSet.from_cidrs(block=previous.blocked, allow=previous.allowed)
        if previous is not None
        else None
    )
    if previous_rules is None:
        diff = RuleDiff(added=rules.block, removed=CidrSet())
        violation = None
    else:
        diff = rules.diff(previous_rules)
        violation = guard_violation(diff, config.guard)
    return Prepared(
        policy=policy,
        target=target,
        rules=rules,
        artifact=artifact,
        snapshots=snapshots,
        previous=previous,
        diff=diff,
        violation=violation,
    )


def _target_paths(target: TargetConfig) -> dict[str, str]:
    if target.response == 403:
        return {"deny": target.output or ""}
    return {"geo": target.http_output or "", "return": target.server_output or ""}


def _print_networks(title: str, networks: CidrSet) -> None:
    items = networks.to_list()
    print(f"  {title}：{len(items)} 个")
    for item in items[:DIFF_LIMIT]:
        print(f"    {item}")
    if len(items) > DIFF_LIMIT:
        print(f"    … 另有 {len(items) - DIFF_LIMIT} 个")


def _print_plan(prepared: Prepared) -> None:
    policy = prepared.policy
    target = prepared.target
    print(f"策略 {policy.name} → 目标 {target.name}（HTTP {target.response}）")
    print("来源快照：")
    for name in prepared.rules.sources:
        snapshot = prepared.snapshots[name]
        print(
            f"  - {name}: {len(snapshot.networks)} 个网段，"
            f"sha256 {snapshot.content_sha256[:12]}，fetched_at {snapshot.fetched_at}"
        )
    print(f"有效拦截：{len(prepared.rules.block)} 个网段；显式放行：{len(prepared.rules.allow)} 个网段")
    if prepared.previous is None:
        print("相对上次应用：首次应用")
    else:
        print(f"相对上次应用：新增 {len(prepared.diff.added)}，移除 {len(prepared.diff.removed)}")
    if not prepared.diff.is_empty:
        _print_networks("新增", prepared.diff.added)
        _print_networks("移除", prepared.diff.removed)
    elif prepared.previous is not None:
        print("规则无变化。")
    paths = _target_paths(target)
    print("目标文件：")
    for item in prepared.artifact.files:
        print(f"  {item.name}: {paths.get(item.name, '?')}")
    print(f"产物摘要：{prepared.artifact.digest}")
    if prepared.violation:
        print(f"guard：{prepared.violation}（应用需要 --accept-change）")
    print("产物预览：")
    for item in prepared.artifact.files:
        lines = item.content.splitlines()
        print(f"  [{item.name}] {paths.get(item.name, '?')}")
        for line in lines[:PREVIEW_LINES]:
            print(f"  {line}")
        if len(lines) > PREVIEW_LINES:
            print(f"  … 另有 {len(lines) - PREVIEW_LINES} 行")


def _confirm(question: str) -> bool:
    if not sys.stdin.isatty():
        raise ConfigError("非交互执行需要显式 --yes")
    try:
        answer = input(question).strip().lower()
    except EOFError:
        return False
    return answer in {"y", "yes"}


def _source_digests(prepared: Prepared) -> dict[str, str]:
    return {
        name: prepared.snapshots[name].content_sha256 for name in prepared.rules.sources
    }


def _run_apply(
    prepared: Prepared,
    store: Store,
    *,
    yes: bool,
    accept_change: bool,
) -> ApplyRecord | None:
    if prepared.violation and not accept_change:
        raise GuardError(
            f"变更超过 guard：{prepared.violation}；人工确认后加 --accept-change"
        )
    if not yes and not _confirm("确认应用以上规则？[y/N] "):
        print("已取消。")
        return None
    if prepared.target.kind != "nginx":
        raise ConfigError(f"v1 没有 {prepared.target.kind} 的应用器")
    applier = NginxApplier(store)
    print("开始应用：备份 → 写入 → nginx -t → systemctl reload")
    record = applier.apply(
        prepared.rules,
        prepared.artifact,
        prepared.target,
        source_digests=_source_digests(prepared),
    )
    print(
        f"已应用目标 {prepared.target.name}：拦截 {len(record.blocked)} 个网段，"
        f"应用时间 {record.applied_at}"
    )
    return record


def _fetch_safely(config: Config, name: str) -> SourceSnapshot:
    try:
        source_config: SourceConfig = config.sources[name]
    except KeyError as exc:
        available = ", ".join(sorted(config.sources)) or "无"
        raise ConfigError(f"来源不存在：{name}（可用：{available}）") from exc
    snapshot = _make_source(source_config).fetch()
    if not snapshot.networks:
        raise GuardError(f"来源 {name} 返回 0 个网段，已拒绝保存")
    return snapshot


def _fetch_many(config: Config, names: list[str], store: Store) -> None:
    fetched: list[SourceSnapshot] = []
    for name in names:
        fetched.append(_fetch_safely(config, name))
    for snapshot in fetched:
        changed = store.save_snapshot(snapshot)
        state = "已更新" if changed else "未变化"
        print(
            f"[fetch] {snapshot.source_id}: {len(snapshot.networks)} 个网段，{state}，"
            f"sha256 {snapshot.content_sha256[:12]}"
        )


def _load_prepared(
    config: Config, policy: PolicyConfig, target: TargetConfig, store: Store
) -> Prepared:
    snapshots = _load_snapshots(policy, store)
    return _prepare(config, policy, target, store, snapshots)


def _cmd_check(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    store = _store_from_args(args)
    print(
        f"配置有效：{len(config.sources)} 个来源，{len(config.policies)} 个策略，"
        f"{len(config.targets)} 个目标"
    )
    for name, source_config in config.sources.items():
        snapshot = store.load_snapshot(name)
        if snapshot is None:
            print(f"  {name}（{source_config.kind}）：尚未拉取")
        else:
            print(
                f"  {name}（{source_config.kind}）：{len(snapshot.networks)} 个网段，"
                f"sha256 {snapshot.content_sha256[:12]}"
            )
    return 0


def _cmd_fetch(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    store = _store_from_args(args)
    names = list(args.sources) if args.sources else list(config.sources)
    if not names:
        raise ConfigError("配置里没有来源可抓取")
    _fetch_many(config, names, store)
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    store = _store_from_args(args)
    policy = _get_policy(config, args.policy)
    target = _get_target(config, args.target)
    _print_plan(_load_prepared(config, policy, target, store))
    return 0


def _cmd_apply(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    store = _store_from_args(args)
    policy = _get_policy(config, args.policy)
    target = _get_target(config, args.target)
    prepared = _load_prepared(config, policy, target, store)
    _print_plan(prepared)
    _run_apply(prepared, store, yes=args.yes, accept_change=args.accept_change)
    return 0


def _cmd_defend(args: argparse.Namespace) -> int:
    if getattr(args, "config", None):
        raise ConfigError("defend 使用预设，不接受 --config")
    config = load_preset(args.preset)
    store = _store_from_args(args)
    policy = _get_policy(config, _resolve_single(config, args.policy, "policy"))
    target = _get_target(config, _resolve_single(config, args.target, "target"))
    if not args.no_fetch:
        _fetch_many(config, list(policy.block_sources), store)
    prepared = _load_prepared(config, policy, target, store)
    _print_plan(prepared)
    if args.dry_run:
        print("dry-run：未应用。")
        return 0
    _run_apply(prepared, store, yes=args.yes, accept_change=args.accept_change)
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    config = _config_or_preset(args)
    store = _store_from_args(args)
    snapshots = store.list_snapshots()
    records = {name: store.load_record(name) for name in config.targets}
    if args.as_json:
        payload = {
            "home": str(store.home),
            "snapshots": [
                {
                    "source_id": snapshot.source_id,
                    "kind": snapshot.kind,
                    "networks": len(snapshot.networks),
                    "fetched_at": snapshot.fetched_at,
                    "content_sha256": snapshot.content_sha256,
                }
                for snapshot in snapshots
            ],
            "targets": {
                name: record.to_dict() if record is not None else None
                for name, record in records.items()
            },
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    print(f"状态目录：{store.home}")
    print("来源快照：")
    if not snapshots:
        print("  （无）")
    for snapshot in snapshots:
        print(
            f"  {snapshot.source_id}: {len(snapshot.networks)} 个网段，"
            f"fetched_at {snapshot.fetched_at}，sha256 {snapshot.content_sha256[:12]}"
        )
    print("目标：")
    if not records:
        print("  （无）")
    for name, record in records.items():
        if record is None:
            print(f"  {name}: 未应用")
        else:
            print(
                f"  {name}: 已应用，策略 {record.policy}，"
                f"{len(record.blocked)} 个拦截网段，时间 {record.applied_at}"
            )
    return 0


def _cmd_rollback(args: argparse.Namespace) -> int:
    config = _config_or_preset(args)
    store = _store_from_args(args)
    target = _get_target(config, args.target)
    if target.kind != "nginx":
        raise ConfigError(f"v1 没有 {target.kind} 的回滚器")
    NginxApplier(store).rollback(target)
    print(f"已回滚目标 {target.name} 到上次应用前状态。")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except NetguardError as exc:
        print(f"infra-netguard: {exc}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130


def defend_main(argv: list[str] | None = None) -> int:
    """一键防御入口，等价于 `infra-netguard defend ...`。"""
    args = list(sys.argv[1:] if argv is None else argv)
    return main(["defend", *args])


if __name__ == "__main__":
    raise SystemExit(main())
