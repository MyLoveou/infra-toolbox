from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from .config import ReleaseConfig, load_config
from .errors import ReleaseError
from .github import create_release, github_repo
from .runner import (
    collect_assets,
    create_and_push_tag,
    current_branch,
    git_output,
    local_tag_exists,
    push_branch,
    remote_tag_exists,
    remote_url,
    repo_root,
    run_command,
    stage_and_commit,
    status_lines,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="infra-release",
        description="Build, tag, and publish a GitHub project with an explicit release plan.",
    )
    parser.add_argument("--config", type=Path, help="path to .infra-release.toml")
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="show the release plan without changing anything")
    plan.add_argument("--tag", help="target tag, for example v1.2.3")

    sub.add_parser("pack", help="run build commands and list release assets")

    ship = sub.add_parser("ship", help="test, build, commit, push, tag, and publish")
    ship.add_argument("--tag", help="target tag, for example v1.2.3")
    ship.add_argument("--dry-run", action="store_true", help="print actions without executing")
    ship.add_argument("--yes", action="store_true", help="execute the release plan")
    ship.add_argument("--skip-tests", action="store_true", help="skip test_commands")

    return parser


def _safe_value(callable, default: str = "<unavailable>") -> str:
    try:
        return callable()
    except Exception:
        return default


def _print_plan(config: ReleaseConfig, tag: str) -> None:
    branch = _safe_value(lambda: current_branch(config.root))
    head = _safe_value(lambda: git_output(["rev-parse", "--short", "HEAD"], config.root))
    status = _safe_value(lambda: "\n".join(status_lines(config.root)), "")
    remote = _safe_value(lambda: remote_url(config.root, config.git.remote))
    github = _safe_value(lambda: github_repo(remote), "<not GitHub>")
    version = config.read_version() or "<not configured>"

    print(f"[infra-release] root: {config.root}")
    print(f"[infra-release] config: {config.path}")
    print(f"[infra-release] branch: {branch}")
    print(f"[infra-release] head: {head}")
    print(f"[infra-release] version: {version}")
    print(f"[infra-release] tag: {tag}")
    print(f"[infra-release] remote: {config.git.remote} ({remote})")
    print(f"[infra-release] github: {github}")
    print(f"[infra-release] dirty: {len(status.splitlines()) if status else 0} file(s)")
    if status:
        for line in status.splitlines():
            print(f"  {line}")
    print("[infra-release] test commands:")
    for command in config.test_commands:
        print(f"  $ {command}")
    print("[infra-release] build commands:")
    for command in config.build_commands:
        print(f"  $ {command}")
    print("[infra-release] asset patterns:")
    for pattern in config.assets:
        print(f"  {pattern}")
    print(
        "[infra-release] git: "
        f"commit={config.git.commit} push={config.git.push} tag={config.git.tag} "
        f"paths={list(config.git.paths)}"
    )
    print(
        "[infra-release] github: "
        f"release={config.github.release} draft={config.github.draft} "
        f"generate_notes={config.github.generate_notes}"
    )


def _run_build(config: ReleaseConfig, dry_run: bool, require_assets: bool = True) -> list[Path]:
    for command in config.build_commands:
        run_command(command, config.root, dry_run=dry_run)
    if dry_run:
        return []
    if not config.assets:
        if require_assets:
            raise ReleaseError("no release assets configured")
        print("[infra-release] no local assets configured; release is handled by CI")
        return []
    assets = collect_assets(config.root, config.assets)
    if not assets:
        raise ReleaseError(
            "no release assets matched; check release.assets and your build output"
        )
    print("[infra-release] assets:")
    for asset in assets:
        print(f"  {asset}")
    return assets


def _preflight(config: ReleaseConfig, tag: str) -> None:
    repo = repo_root(config.root)
    try:
        config.root.relative_to(repo)
    except ValueError as exc:
        raise ReleaseError(f"config root is outside the git repository: {config.root}") from exc

    current_branch(config.root)
    if config.git.commit and not config.git.paths:
        raise ReleaseError("git.commit is true but git.paths is empty")
    if config.github.release and not config.git.tag:
        raise ReleaseError("github.release requires git.tag=true")
    if config.github.release and not config.git.push:
        raise ReleaseError("github.release requires git.push=true")
    if config.github.release and not shutil.which("gh") and not (
        os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    ):
        raise ReleaseError("GitHub Release needs gh or GITHUB_TOKEN/GH_TOKEN")

    if config.git.tag:
        if local_tag_exists(tag, config.root):
            raise ReleaseError(f"local tag already exists: {tag}")
        if remote_tag_exists(tag, config.root, config.git.remote):
            raise ReleaseError(f"remote tag already exists: {tag}")

    if not config.git.commit and status_lines(config.root):
        raise ReleaseError("working tree is dirty but git.commit=false; commit or stash first")


def _execute(config: ReleaseConfig, tag: str, skip_tests: bool) -> None:
    _preflight(config, tag)

    if not skip_tests:
        for command in config.test_commands:
            run_command(command, config.root)

    assets = _run_build(config, dry_run=False, require_assets=config.github.release)
    branch = current_branch(config.root)
    remote = remote_url(config.root, config.git.remote)

    if config.git.commit:
        message = config.commit_message.format(tag=tag)
        stage_and_commit(config.root, config.git.paths, message, dry_run=False)
    if config.git.push:
        push_branch(config.root, config.git.remote, branch, dry_run=False)
    if config.git.tag:
        create_and_push_tag(
            config.root,
            config.git.remote,
            tag,
            push=config.git.push,
            dry_run=False,
        )
    create_release(config, tag, remote, assets, dry_run=False)


def _cmd_plan(config: ReleaseConfig, tag: str | None) -> int:
    target = config.resolve_tag(tag)
    _print_plan(config, target)
    return 0


def _cmd_pack(config: ReleaseConfig) -> int:
    _run_build(config, dry_run=False)
    return 0


def _cmd_ship(config: ReleaseConfig, tag: str | None, dry_run: bool, yes: bool, skip_tests: bool) -> int:
    target = config.resolve_tag(tag)
    _print_plan(config, target)
    if dry_run:
        print("[infra-release] dry run; nothing changed")
        return 0
    if not yes:
        print("[infra-release] not executed; re-run with --yes to apply this plan")
        return 2
    _execute(config, target, skip_tests)
    print(f"[infra-release] release complete: {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        if args.command == "plan":
            return _cmd_plan(config, args.tag)
        if args.command == "pack":
            return _cmd_pack(config)
        return _cmd_ship(config, args.tag, args.dry_run, args.yes, args.skip_tests)
    except ReleaseError as exc:
        print(f"[infra-release] error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
