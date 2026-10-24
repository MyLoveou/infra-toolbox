from __future__ import annotations

import glob
import subprocess
from pathlib import Path

from .errors import ReleaseError


def run_command(command: str, cwd: Path, dry_run: bool = False) -> None:
    print(f"$ {command}")
    if dry_run:
        return
    result = subprocess.run(command, check=False, cwd=cwd, shell=True)
    if result.returncode != 0:
        raise ReleaseError(f"command failed with exit code {result.returncode}: {command}")


def run_git(args: list[str], cwd: Path, dry_run: bool = False) -> None:
    command = ["git", *args]
    print("$ " + " ".join(command))
    if dry_run:
        return
    result = subprocess.run(command, check=False, cwd=cwd)
    if result.returncode != 0:
        raise ReleaseError(f"git command failed with exit code {result.returncode}: {' '.join(command)}")


def git_output(args: list[str], cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=False,
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        raise ReleaseError(f"git command failed: git {' '.join(args)}: {message}")
    return result.stdout.strip()


def repo_root(cwd: Path) -> Path:
    return Path(git_output(["rev-parse", "--show-toplevel"], cwd)).resolve()


def current_branch(cwd: Path) -> str:
    branch = git_output(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
    if branch == "HEAD":
        raise ReleaseError("detached HEAD is not supported; check out a branch first")
    return branch


def status_lines(cwd: Path) -> list[str]:
    output = git_output(["status", "--porcelain"], cwd)
    return [line for line in output.splitlines() if line]


def remote_url(cwd: Path, remote: str) -> str:
    return git_output(["remote", "get-url", remote], cwd)


def local_tag_exists(tag: str, cwd: Path) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}"],
        cwd=cwd,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return result.returncode == 0


def remote_tag_exists(tag: str, cwd: Path, remote: str) -> bool:
    output = git_output(["ls-remote", "--tags", remote, f"refs/tags/{tag}"], cwd)
    return bool(output)


def staged_changes(cwd: Path) -> bool:
    result = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=cwd,
        check=False,
    )
    return result.returncode != 0


def collect_assets(root: Path, patterns: tuple[str, ...]) -> list[Path]:
    assets: dict[Path, None] = {}
    for pattern in patterns:
        for match in glob.glob(str(root / pattern), recursive=True):
            path = Path(match)
            if path.is_file():
                assets[path.resolve()] = None
    return sorted(assets)


def stage_and_commit(
    cwd: Path,
    paths: tuple[str, ...],
    message: str,
    dry_run: bool,
) -> bool:
    if not paths:
        raise ReleaseError("git.paths is empty; configure explicit paths before enabling commit")
    run_git(["add", "--", *paths], cwd, dry_run)
    if dry_run:
        run_git(["commit", "-m", message], cwd, dry_run)
        return True
    if not staged_changes(cwd):
        print("[infra-release] no staged changes; skipping commit")
        return False
    run_git(["commit", "-m", message], cwd)
    return True


def push_branch(cwd: Path, remote: str, branch: str, dry_run: bool) -> None:
    run_git(["push", remote, f"{branch}:{branch}"], cwd, dry_run)


def create_and_push_tag(cwd: Path, remote: str, tag: str, push: bool, dry_run: bool) -> None:
    if local_tag_exists(tag, cwd):
        raise ReleaseError(f"local tag already exists: {tag}")
    run_git(["tag", tag], cwd, dry_run)
    if push:
        run_git(["push", remote, tag], cwd, dry_run)
