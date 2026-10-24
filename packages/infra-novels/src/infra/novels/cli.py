from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

from .api import NovelsApi
from .errors import NovelsError
from .platforms import DEFAULT_PLATFORMS, PLATFORMS
from .service import ensure_service, stop_service
from .workflow import (
    enrich_results,
    read_list,
    run_auto,
    run_interactive,
    write_metadata,
    write_outputs,
)

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        with contextlib.suppress(Exception):
            _stream.reconfigure(encoding="utf-8", errors="replace")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="infra-novels",
        description="Search novels through infra-service and build metadata cards.",
    )
    parser.add_argument("--list", help="text file with one title per line")
    parser.add_argument("--out", required=True, type=Path, help="theme 素材目录")
    parser.add_argument("--platform", default=",".join(DEFAULT_PLATFORMS))
    parser.add_argument("--api-base", default=os.environ.get("INFRA_API_URL", "http://127.0.0.1:8010/api/v1"))
    parser.add_argument("--api-key", default=os.environ.get("INFRA_API_KEY"))
    parser.add_argument("--infra-dir", type=Path, default=Path(os.environ["INFRA_DIR"]) if os.environ.get("INFRA_DIR") else None)
    parser.add_argument("--python", default=sys.executable, help="Python used to start infra-service")
    parser.add_argument("--start-service", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--max", type=int, default=0, help="process only the first N titles")
    parser.add_argument("--auto", action="store_true", help="non-interactive matching")
    parser.add_argument("--dry-run", action="store_true", help="search only; do not download or write")
    parser.add_argument("--from-json", type=Path, help="regenerate outputs from an existing metadata JSON")
    parser.add_argument("--enrich", type=Path, help="fill missing word count/status in an existing JSON")
    return parser


def _platforms(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _api(args: argparse.Namespace) -> NovelsApi:
    return NovelsApi(args.api_base, api_key=args.api_key, timeout=args.timeout)


def _from_json(args: argparse.Namespace) -> int:
    data = json.loads(args.from_json.read_text(encoding="utf-8"))
    write_outputs(data.get("items", []), args.out)
    print(f"已从 {args.from_json} 重新生成：相关/书籍资料.md、相关/书籍链接.md、素材/封面索引.html")
    return 0


def _enrich(args: argparse.Namespace) -> int:
    data = json.loads(args.enrich.read_text(encoding="utf-8"))
    process = ensure_service(args.api_base, args.infra_dir, args.start_service, args.python)
    try:
        with _api(args) as api:
            fixed = enrich_results(api, data.get("items", []))
    finally:
        stop_service(process)
    data["items"] = data.get("items", [])
    args.enrich.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    write_outputs(data["items"], args.out)
    print(f"补全 {fixed} 本，已重写 {args.enrich} 并重新生成产出")
    return 0


def _list(args: argparse.Namespace) -> int:
    if args.max and args.max < 1:
        raise NovelsError("--max must be >= 1")
    titles = read_list(args.list)
    if not titles:
        raise NovelsError("title list is empty")
    platforms = _platforms(args.platform)
    if not platforms:
        raise NovelsError("no platforms configured")

    print(
        f"共 {len(titles)} 条，平台优先级："
        f"{[PLATFORMS.get(platform, {}).get('label', platform) for platform in platforms]}?"
        f"输出：{args.out}"
    )
    if args.dry_run:
        print("[dry-run] 不会下载图片或写文件")

    process = ensure_service(args.api_base, args.infra_dir, args.start_service, args.python)
    results = []
    aborted = False
    try:
        with _api(args) as api:
            for index, title in enumerate(titles[: args.max or None], 1):
                print(f"[{index}/{len(titles)}] {title}")
                result = (
                    run_auto(api, title, platforms, args.out / "封面", args.dry_run)
                    if args.auto or args.dry_run
                    else run_interactive(api, title, platforms, args.out / "封面", args.dry_run)
                )
                results.append(result)
                print(f"    -> {result.get('status')}: {result.get('title') or result.get('error', '')}")
    except KeyboardInterrupt:
        aborted = True
        print("\n已中止，保存已完成的部分。")
    finally:
        stop_service(process)

    if not args.dry_run:
        metadata = write_metadata(results, args.out, aborted)
        write_outputs(results, args.out)
        ok = sum(1 for result in results if result.get("status") == "ok")
        print(f"\n完成：成功 {ok}/{len(results)}，元数据写入 {metadata}")
        print(f"资料卡：{args.out.parent / '相关' / '书籍资料.md'}")
        print(f"链接清单：{args.out.parent / '相关' / '书籍链接.md'}")
        print(f"封面索引：{args.out / '封面索引.html'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.from_json:
            return _from_json(args)
        if args.enrich:
            return _enrich(args)
        if not args.list:
            raise NovelsError("需要 --list、--from-json 或 --enrich")
        return _list(args)
    except (NovelsError, OSError, ValueError) as exc:
        print(f"[novels] error: {exc}", file=sys.stderr)
        return 2
