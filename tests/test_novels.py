from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from infra.novels.api import NovelsApi
from infra.novels.errors import NovelsError
from infra.novels.workflow import (
    enrich_results,
    run_auto,
    safe_stem,
    title_similarity,
    to_candidate,
    write_metadata,
    write_outputs,
)


def test_novels_api_search_and_api_key() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("X-API-Key")
        return httpx.Response(
            200,
            json={"code": 0, "data": {"items": [{"book_name": "Test", "book_id": "1"}]}},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        api = NovelsApi("http://example.test/api/v1", api_key="secret", client=client)
        items = api.search("qidian", "test")

    assert items[0]["book_name"] == "Test"
    assert "qidian/search" in seen["url"]
    assert "q=" in seen["url"]
    assert seen["key"] == "secret"


def test_novels_api_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": 2, "message": "failed"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        api = NovelsApi("http://example.test/api/v1", client=client)
        with pytest.raises(NovelsError):
            api.search("fanqie", "test")


def test_similarity_and_candidate() -> None:
    assert title_similarity("Test Book", "TestBook") == 1.0
    assert safe_stem('a/b:c*?"') == "a_b_c_"

    candidate = to_candidate(
        "qidian",
        {
            "book_name": "Test Book",
            "author": "Author",
            "book_id": 123,
            "word_count": 10000,
            "status": "ongoing",
        },
    )

    assert candidate["book_id"] == "123"
    assert candidate["url"].endswith("/book/123/")
    assert candidate["platform"] == "起点读书"


def test_run_auto_and_outputs(tmp_path: Path) -> None:
    class FakeApi:
        def search(self, platform: str, keyword: str):
            return [
                {
                    "book_name": keyword,
                    "author": "Author",
                    "abstract": "Summary",
                    "book_id": "1",
                    "word_count": 12000,
                    "status": "complete",
                }
            ]

        def book(self, platform: str, book_id: str):
            return {}

    result = run_auto(
        FakeApi(),
        "Test Book",
        ["qidian"],
        tmp_path / "素材" / "封面",
        dry_run=True,
    )

    assert result["status"] == "ok"
    assert result["title"] == "Test Book"
    assert result["status_label"] == "完结"

    out = tmp_path / "素材"
    metadata = write_metadata([result], out, aborted=False)
    write_outputs([result], out)

    payload = json.loads(metadata.read_text(encoding="utf-8"))
    assert payload["ok"] == 1
    assert (out.parent / "相关" / "书籍资料.md").is_file()
    assert (out / "封面索引.html").is_file()


def test_enrich_results() -> None:
    class FakeApi:
        def book(self, platform: str, book_id: str):
            return {"word_count": 34567, "status": "ongoing"}

    rows = [{"status": "ok", "title": "Book", "platform_id": "qidian", "book_id": "1"}]
    fixed = enrich_results(FakeApi(), rows)

    assert fixed == 1
    assert rows[0]["word_count"] == 34567
    assert rows[0]["status_label"] == "连载"
