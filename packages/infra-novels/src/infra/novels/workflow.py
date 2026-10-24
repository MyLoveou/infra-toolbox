from __future__ import annotations

import json
import re
import time
import unicodedata
from datetime import UTC, datetime
from difflib import SequenceMatcher
from html import escape
from pathlib import Path
from typing import Any

import httpx

from .api import NovelsApi
from .platforms import AUTO_ACCEPT_THRESHOLD, PLATFORMS, STATUS_LABELS

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024

_IMG_MAGIC = {
    b"\x89PNG\r\n\x1a\n": ".png",
    b"\xff\xd8\xff": ".jpg",
    b"GIF87a": ".gif",
    b"GIF89a": ".gif",
    b"RIFF": ".webp",
}

_COVER_INDEX_CSS = """
  body { font-family: -apple-system, "Microsoft YaHei", sans-serif; background:#f5f5f7; margin:0; padding:24px; }
  h1 { font-size:20px; margin:0 0 16px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(170px,1fr)); gap:16px; }
  .card { background:#fff; border-radius:10px; overflow:hidden; box-shadow:0 1px 4px rgba(0,0,0,.08);
          text-decoration:none; color:#222; display:flex; flex-direction:column; }
  .card:hover { box-shadow:0 4px 16px rgba(0,0,0,.15); }
  .cover { width:100%; aspect-ratio:3/4; object-fit:cover; background:#eee; display:block; }
  .placeholder { display:flex; align-items:center; justify-content:center; color:#aaa; font-size:13px; }
  .meta { padding:10px 12px; }
  .title { font-size:14px; font-weight:600; margin:0 0 4px; line-height:1.35; }
  .sub { font-size:12px; color:#888; line-height:1.5; }
  .tag { display:inline-block; font-size:11px; padding:1px 6px; border-radius:4px; background:#eef; color:#557; }
"""


def norm_text(value: str) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKC", value).lower()
    return re.sub(r"[\s\u3000\W_]+", "", value, flags=re.UNICODE)


def title_similarity(left: str, right: str) -> float:
    left_norm, right_norm = norm_text(left), norm_text(right)
    if not left_norm or not right_norm:
        return 0.0
    if left_norm == right_norm:
        return 1.0
    return SequenceMatcher(None, left_norm, right_norm).ratio()


def safe_stem(title: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", title)[:60] or "novel"


def detect_image_suffix(data: bytes) -> str | None:
    for magic, suffix in _IMG_MAGIC.items():
        if data[: len(magic)] == magic:
            if magic == b"RIFF" and data[8:12] != b"WEBP":
                continue
            return suffix
    return None


def to_candidate(platform: str, item: dict[str, Any]) -> dict[str, Any]:
    config = PLATFORMS[platform]
    book_id = str(item.get("book_id") or "").strip()
    return {
        "title": str(item.get("book_name") or "").strip(),
        "author": str(item.get("author") or ""),
        "synopsis": str(item.get("abstract") or ""),
        "cover_url": str(item.get("cover") or ""),
        "word_count": item.get("word_count") or 0,
        "status": str(item.get("status") or ""),
        "category": str(item.get("category") or ""),
        "book_id": book_id,
        "url": config["url"].format(book_id=book_id) if book_id else "",
        "platform": config["label"],
        "platform_id": platform,
    }


def search_all(api: NovelsApi, keyword: str, platforms: list[str]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for platform in platforms:
        if platform not in PLATFORMS:
            continue
        try:
            items = api.search(platform, keyword)
        except Exception as exc:
            print(f"  [搜索] {PLATFORMS[platform]['label']} 失败：{exc}")
            continue
        candidates.extend(to_candidate(platform, item) for item in items)
        time.sleep(0.3)
    return candidates


def download_cover(url: str, dest_dir: Path, stem: str) -> str | None:
    if not url:
        return None
    try:
        response = httpx.get(url, timeout=20)
        response.raise_for_status()
        data = response.content
    except httpx.HTTPError:
        return None
    if not (64 <= len(data) <= MAX_IMAGE_BYTES):
        return None
    if not (response.headers.get("content-type") or "").startswith("image/"):
        return None
    suffix = detect_image_suffix(data)
    if suffix is None:
        return None
    dest_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{stem}{suffix}"
    (dest_dir / filename).write_bytes(data)
    return filename


def crawl(
    api: NovelsApi,
    candidate: dict[str, Any],
    cover_dir: Path,
    dry_run: bool,
) -> dict[str, Any]:
    result = {
        "title": candidate["title"],
        "author": candidate["author"],
        "synopsis": candidate["synopsis"],
        "cover_url": candidate["cover_url"],
        "word_count": candidate["word_count"],
        "status_label": STATUS_LABELS.get(candidate["status"], candidate["status"])
        if candidate["status"]
        else "",
        "category": candidate.get("category", ""),
        "url": candidate["url"],
        "platform": candidate["platform"],
        "platform_id": candidate.get("platform_id", ""),
        "book_id": candidate.get("book_id", ""),
    }
    if not result.get("word_count") and candidate.get("book_id") and not dry_run:
        detail = api.book(candidate["platform_id"], candidate["book_id"])
        if detail.get("word_count"):
            result["word_count"] = detail["word_count"]
        if detail.get("status") and not result.get("status_label"):
            result["status_label"] = STATUS_LABELS.get(detail["status"], detail["status"])
    if not dry_run and candidate["cover_url"]:
        filename = download_cover(candidate["cover_url"], cover_dir, safe_stem(candidate["title"]))
        result["cover_file"] = f"封面/{filename}" if filename else ""
    return result


def print_results(candidates: list[dict[str, Any]]) -> None:
    print(f"  共 {len(candidates)} 条结果（跨平台，按相似度排序）：")
    for index, candidate in enumerate(candidates):
        count = f"{candidate['word_count'] // 10000}万字" if candidate.get("word_count") else ""
        extra = " | ".join(value for value in (candidate["author"], count) if value)
        suffix = f" | {extra}" if extra else ""
        print(f"    {index}) [{candidate['platform']}] {candidate['title']}{suffix}")


def run_interactive(
    api: NovelsApi,
    item: str,
    platforms: list[str],
    cover_dir: Path,
    dry_run: bool,
    prompt=input,
) -> dict[str, Any]:
    candidates = search_all(api, item, platforms)
    if not candidates:
        print("  [未搜索到结果]")
        while True:
            choice = prompt("  输入序号选择，s=跳过，q=退出： ").strip()
            if choice == "s":
                return {"query": item, "status": "skipped"}
            if choice == "q":
                raise KeyboardInterrupt
            print("    无效输入。")
    candidates.sort(key=lambda candidate: title_similarity(item, candidate["title"]), reverse=True)
    if title_similarity(item, candidates[0]["title"]) == 1.0:
        best = candidates[0]
        print(f"  [完全匹配] {best['title']} | {best['author']} | {best['platform']}")
        result = crawl(api, best, cover_dir, dry_run)
        result.update({"query": item, "status": "ok"})
        return result
    print_results(candidates)
    max_index = len(candidates) - 1
    while True:
        choice = prompt("  输入序号选择，s=跳过，q=退出： ").strip()
        if choice == "s":
            return {"query": item, "status": "skipped"}
        if choice == "q":
            raise KeyboardInterrupt
        if choice.isdigit() and 0 <= int(choice) <= max_index:
            result = crawl(api, candidates[int(choice)], cover_dir, dry_run)
            result.update({"query": item, "status": "ok"})
            return result
        print("    无效输入。")


def run_auto(
    api: NovelsApi,
    item: str,
    platforms: list[str],
    cover_dir: Path,
    dry_run: bool,
) -> dict[str, Any]:
    candidates = search_all(api, item, platforms)
    if not candidates:
        return {"query": item, "status": "not_found", "error": "未搜索到结果"}
    scored = sorted(
        ((title_similarity(item, candidate["title"]), candidate) for candidate in candidates),
        key=lambda value: value[0],
        reverse=True,
    )
    best_score, best = scored[0]
    if best_score < AUTO_ACCEPT_THRESHOLD:
        return {
            "query": item,
            "status": "needs_review",
            "error": f"未找到高度匹配（最高相似度 {best_score:.2f}）",
            "candidates": [
                {
                    "title": candidate["title"],
                    "author": candidate["author"],
                    "url": candidate["url"],
                    "platform": candidate["platform"],
                    "similarity": round(score, 4),
                }
                for score, candidate in scored[:5]
            ],
        }
    result = crawl(api, best, cover_dir, dry_run)
    result.update({"query": item, "status": "ok"})
    return result


def read_list(path: Path) -> list[str]:
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        value = line.strip()
        if value and not value.startswith("#"):
            items.append(value)
    return items


def _wc_text(result: dict[str, Any]) -> str:
    count = result.get("word_count") or 0
    return f"{count / 10000:.1f}万字" if count else ""


def _build_cover_index(items: list[dict[str, Any]]) -> str:
    cards = []
    for result in items:
        title = escape(result.get("title", ""))
        author = escape(result.get("author", ""))
        platform = escape(result.get("platform", ""))
        status = escape(result.get("status_label", ""))
        url = escape(result.get("url", ""))
        cover = result.get("cover_file", "")
        image = (
            f'<img class="cover" src="{escape(cover)}" loading="lazy" alt="{title}">'
            if cover
            else '<div class="cover placeholder">无封面</div>'
        )
        sub = " ? ".join(value for value in (author, _wc_text(result), status) if value)
        open_tag = f'<a class="card" href="{url}" target="_blank">' if url else '<div class="card">'
        close_tag = "</a>" if url else "</div>"
        cards.append(
            f'{open_tag}{image}<div class="meta">'
            f'<div class="title">{title}</div>'
            f'<div class="sub">{sub}</div>'
            f'<div class="sub"><span class="tag">{platform}</span></div>'
            f"</div>{close_tag}"
        )
    return (
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="UTF-8">\n'
        f"<title>封面索引</title>\n<style>{_COVER_INDEX_CSS}</style>\n</head>\n<body>\n"
        f'<h1>封面索引（共 {len(items)} 本）</h1>\n<div class="grid">\n'
        + "\n".join(cards)
        + "\n</div>\n</body>\n</html>\n"
    )


def write_outputs(results: list[dict[str, Any]], out_dir: Path) -> None:
    items = [result for result in results if result.get("status") == "ok"]
    if not items:
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    related_dir = out_dir.parent / "相关"
    related_dir.mkdir(parents=True, exist_ok=True)

    link_lines = ["# 书籍链接", ""]
    for result in items:
        if result.get("url"):
            author = f" 作者：{result['author']}" if result.get("author") else ""
            link_lines.append(f"- ?{result['title']}?{author} ? {result['url']}")
    (related_dir / "书籍链接.md").write_text("\n".join(link_lines) + "\n", encoding="utf-8")

    lines = ["# 书籍资料", "", f"共 {len(items)} 本", ""]
    lines.append("| 书名 | 作者 | 字数 | 状态 | 平台 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for result in items:
        lines.append(
            f"| {result.get('title', '')} | {result.get('author', '')} | {_wc_text(result)} | "
            f"{result.get('status_label', '')} | {result.get('platform', '')} |"
        )
    lines.append("")
    for result in items:
        lines.append(f"## ?{result.get('title', '')}?")
        meta = " ? ".join(
            value
            for value in (
                f"作者：{result['author']}" if result.get("author") else "",
                f"平台：{result['platform']}" if result.get("platform") else "",
                _wc_text(result),
                result.get("status_label", ""),
                f"分类：{result['category']}" if result.get("category") else "",
            )
            if value
        )
        lines.append(f"- {meta}")
        if result.get("cover_file"):
            lines.append(f"- 封面：素材/{result['cover_file']}")
        if result.get("url"):
            lines.append(f"- 链接：{result['url']}")
        if result.get("synopsis"):
            lines.append(f"- 简介：{result['synopsis']}")
        lines.append("")
    (related_dir / "书籍资料.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / "封面索引.html").write_text(_build_cover_index(items), encoding="utf-8")


def write_metadata(results: list[dict[str, Any]], out_dir: Path, aborted: bool) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "aborted": aborted,
        "total": len(results),
        "ok": sum(1 for result in results if result.get("status") == "ok"),
        "items": results,
    }
    target = out_dir / "小说元数据.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def _book_id_from_url(url: str) -> str:
    if not url:
        return ""
    match = re.search(r"/book/(\d+)", url) or re.search(r"/page/(\d+)", url)
    return match.group(1) if match else ""


def enrich_results(api: NovelsApi, items: list[dict[str, Any]]) -> int:
    labels = {config["label"]: platform for platform, config in PLATFORMS.items()}
    fixed = 0
    for result in items:
        if result.get("status") != "ok":
            continue
        if result.get("word_count") and result.get("status_label"):
            continue
        platform = result.get("platform_id") or labels.get(result.get("platform", ""), "")
        book_id = str(result.get("book_id") or "") or _book_id_from_url(result.get("url", ""))
        if not platform or not book_id:
            continue
        detail = api.book(platform, book_id)
        changed = False
        if not result.get("word_count") and detail.get("word_count"):
            result["word_count"] = detail["word_count"]
            changed = True
        if not result.get("status_label") and detail.get("status"):
            result["status_label"] = STATUS_LABELS.get(detail["status"], detail["status"])
            changed = True
        if not result.get("book_id"):
            result["book_id"] = book_id
        if not result.get("platform_id"):
            result["platform_id"] = platform
        if changed:
            fixed += 1
            print(f"  补全：{result.get('title')} -> {result.get('word_count')}字 / {result.get('status_label')}")
    return fixed
