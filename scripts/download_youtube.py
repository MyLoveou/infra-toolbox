#!/usr/bin/env python3
"""YouTube 视频批量下载工具（infra 共享工具，基于 yt-dlp + ffmpeg）。

用法：
    # 单个 / 清单
    python scripts/download_youtube.py --url "https://youtu.be/xxx" --out <目录>
    python scripts/download_youtube.py --list urls.txt --out <目录>

    # 整频道 + 筛选（标题含 PV/CM/Web/CV、时长 <= 600s）
    python scripts/download_youtube.py --channel "https://www.youtube.com/@频道/videos" \
        --match "PV,CM,Web,CV" --max-duration 600 --out <目录>

    # 只下音频（BGM）
    ... --audio-only

    # 国内需代理；年龄限制视频用 cookies.txt
    ... --proxy http://127.0.0.1:7890 --cookies cookies.txt

说明：
- 频道模式会先「列出视频 → 按标题/时长过滤 → 逐条下载」，避免 match_filter 误过滤频道本身；
- 默认优先 H.264(avc1)+AAC，输出 mp4，Premiere/剪映友好；
- 已下载记录在 <out>/.download-archive.txt，重跑自动跳过；
- YouTube 新版提取需要 JS 运行时（默认用 node）；没有 node 可传 --js-runtimes ""。
"""
from __future__ import annotations

import argparse
import contextlib
import sys
from pathlib import Path

import yt_dlp

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        with contextlib.suppress(Exception):
            _s.reconfigure(encoding="utf-8", errors="replace")


def _parse_runtimes(raw: str) -> dict:
    return {r.strip(): {} for r in (raw or "").split(",") if r.strip()}


def _download_opts(out_dir: Path, max_height: int, audio_only: bool, runtimes: dict) -> dict:
    opts: dict = {
        "outtmpl": str(out_dir / "%(title)s [%(id)s].%(ext)s"),
        "download_archive": str(out_dir / ".download-archive.txt"),
        "ignoreerrors": True,
        "noplaylist": True,
        "windowsfilenames": True,
        "trim_file_name": 120,
        "retries": 5,
        "fragment_retries": 5,
        "js_runtimes": runtimes,
    }
    if audio_only:
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
        ]
    else:
        h = max_height
        opts["format"] = (
            f"bestvideo[height<={h}][vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
            f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
        )
        opts["merge_output_format"] = "mp4"
    return opts


def _flat_opts(proxy: str | None, runtimes: dict) -> dict:
    opts: dict = {
        "extract_flat": "in_playlist",
        "quiet": True,
        "skip_download": True,
        "js_runtimes": runtimes,
    }
    if proxy:
        opts["proxy"] = proxy
    return opts


def extract_entries(url: str, proxy: str | None, runtimes: dict) -> list[dict]:
    with yt_dlp.YoutubeDL(_flat_opts(proxy, runtimes)) as ydl:
        info = ydl.extract_info(url, download=False)
    return info.get("entries") or []


def filter_entries(entries: list[dict], keywords: list[str], max_duration: int | None) -> list[dict]:
    out = []
    for e in entries:
        title = (e.get("title") or "")
        if keywords and not any(k.upper() in title.upper() for k in keywords):
            continue
        d = e.get("duration")
        if max_duration and d is not None and d > max_duration:
            continue
        out.append(e)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="YouTube 视频批量下载（yt-dlp）")
    ap.add_argument("--list", help="链接清单文件（一行一个）")
    ap.add_argument("--url", action="append", default=[], help="单个链接，可重复")
    ap.add_argument("--channel", help="频道/播放列表 URL（先列表再过滤下载）")
    ap.add_argument("--match", help="频道模式下只下标题含关键词的视频（逗号分隔，如 PV,CM,Web,CV）")
    ap.add_argument("--max-duration", type=int, help="只下载时长不超过 N 秒的视频")
    ap.add_argument("--dump-list", help="只把关过滤后的视频链接写入文件，不下载")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--max-height", type=int, default=1080, help="画质上限，默认 1080")
    ap.add_argument("--audio-only", action="store_true", help="只下音频（mp3）")
    ap.add_argument("--cookies", help="cookies.txt 路径")
    ap.add_argument("--js-runtimes", default="node", help="JS 运行时（逗号分隔，默认 node）")
    ap.add_argument("--proxy", help="代理地址，如 http://127.0.0.1:7890")
    args = ap.parse_args()

    runtimes = _parse_runtimes(args.js_runtimes)
    keywords = [k.strip() for k in (args.match or "").split(",") if k.strip()]

    targets: list[str] = list(args.url)
    if args.list:
        p = Path(args.list)
        if not p.exists():
            print(f"清单不存在：{p}", file=sys.stderr)
            return 2
        for line in p.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                targets.append(s)

    if args.channel:
        print(f"列出频道：{args.channel}")
        entries = extract_entries(args.channel, args.proxy, runtimes)
        print(f"  频道共 {len(entries)} 个视频")
        picked = filter_entries(entries, keywords, args.max_duration)
        print(f"  过滤后 {len(picked)} 个（关键词={keywords or '不限'}，时长≤{args.max_duration or '不限'}s）")
        for e in picked:
            vid = e.get("id")
            if vid:
                targets.append(f"https://www.youtube.com/watch?v={vid}")
        if args.dump_list:
            Path(args.dump_list).write_text("\n".join(targets) + "\n", encoding="utf-8")
            print(f"  清单已写入 {args.dump_list}")
            return 0

    if not targets:
        print("没有目标。用 --url / --list / --channel 指定。", file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    opts = _download_opts(out_dir, args.max_height, args.audio_only, runtimes)
    if args.cookies:
        opts["cookiefile"] = args.cookies
    if args.proxy:
        opts["proxy"] = args.proxy

    print(f"开始下载 {len(targets)} 个视频，输出：{out_dir}")
    ok = fail = 0
    for i, url in enumerate(targets, 1):
        print(f"\n[{i}/{len(targets)}] {url}")
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ret = ydl.download([url])
            if ret == 0:
                ok += 1
            else:
                fail += 1
        except Exception as exc:
            fail += 1
            print(f"  失败：{type(exc).__name__}: {exc}", file=sys.stderr)

    print(f"\n完成：成功 {ok}，失败 {fail}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
