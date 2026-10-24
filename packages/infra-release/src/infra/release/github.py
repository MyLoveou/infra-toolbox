from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .config import ReleaseConfig
from .errors import ReleaseError

GITHUB_RE = re.compile(r"github\.com[:/](?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?$")


def github_repo(remote: str) -> str:
    cleaned = remote.strip().rstrip("/")
    cleaned = cleaned.removesuffix(".git")
    match = GITHUB_RE.search(cleaned)
    if not match:
        raise ReleaseError(f"cannot derive GitHub owner/repo from remote: {remote}")
    return f"{match.group('owner')}/{match.group('repo')}"


def create_release(
    config: ReleaseConfig,
    tag: str,
    remote: str,
    assets: list[Path],
    dry_run: bool,
) -> None:
    if not config.github.release:
        print("[infra-release] github.release is false; skipping GitHub Release")
        return

    repo = github_repo(remote)
    if dry_run:
        print(f"[infra-release] would create GitHub Release {tag} in {repo}")
        for asset in assets:
            print(f"  - {asset}")
        return

    gh = shutil.which("gh")
    if gh:
        _create_with_gh(config, tag, repo, assets)
    else:
        _create_with_api(config, tag, repo, assets)


def _create_with_gh(
    config: ReleaseConfig,
    tag: str,
    repo: str,
    assets: list[Path],
) -> None:
    command = [
        "gh",
        "release",
        "create",
        tag,
        "--repo",
        repo,
        "--title",
        tag,
        "--verify-tag",
    ]
    if config.notes:
        command.extend(["--notes", config.notes])
    elif config.github.generate_notes:
        command.append("--generate-notes")
    if config.github.draft:
        command.append("--draft")
    if config.github.prerelease:
        command.append("--prerelease")
    command.extend(str(asset) for asset in assets)
    print("$ " + " ".join(command))
    result = subprocess.run(command, check=False, cwd=config.root)
    if result.returncode != 0:
        raise ReleaseError(f"gh release create failed with exit code {result.returncode}")


def _create_with_api(
    config: ReleaseConfig,
    tag: str,
    repo: str,
    assets: list[Path],
) -> None:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        raise ReleaseError("gh is not installed and GITHUB_TOKEN or GH_TOKEN is not set")

    payload = {
        "tag_name": tag,
        "name": tag,
        "draft": config.github.draft,
        "prerelease": config.github.prerelease,
    }
    if config.notes:
        payload["body"] = config.notes
    elif config.github.generate_notes:
        payload["generate_release_notes"] = True

    url = f"{config.github.api_url}/repos/{repo}/releases"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "infra-release",
        },
    )
    try:
        with urllib.request.urlopen(request) as response:
            release = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ReleaseError(f"GitHub release API failed ({exc.code}): {detail}") from exc

    upload_url = release["upload_url"].split("{", 1)[0]
    for asset in assets:
        query = urllib.parse.urlencode({"name": asset.name})
        upload = urllib.request.Request(
            f"{upload_url}?{query}",
            data=asset.read_bytes(),
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/octet-stream",
                "User-Agent": "infra-release",
            },
        )
        try:
            with urllib.request.urlopen(upload):
                pass
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise ReleaseError(f"GitHub asset upload failed ({exc.code}): {detail}") from exc
