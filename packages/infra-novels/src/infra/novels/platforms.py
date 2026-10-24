from __future__ import annotations

PLATFORMS = {
    "qidian": {
        "label": "起点读书",
        "search": "/qidian/search",
        "params": {"page_count": 20},
        "url": "https://www.qidian.com/book/{book_id}/",
        "book": "/qidian/book/{book_id}",
    },
    "fanqie": {
        "label": "番茄小说",
        "search": "/fanqie/search",
        "params": {"page_count": 20},
        "url": "https://fanqienovel.com/page/{book_id}",
        "book": "/fanqie/book/{book_id}",
    },
    "ciweimao": {
        "label": "刺猬猫",
        "search": "/ciweimao/search",
        "params": {"page": 1},
        "url": "https://www.ciweimao.com/book/{book_id}",
        "book": "/ciweimao/book/{book_id}",
    },
}

DEFAULT_PLATFORMS = ["qidian", "fanqie", "ciweimao"]
STATUS_LABELS = {"ongoing": "连载", "complete": "完结", "hiatus": "断更"}
AUTO_ACCEPT_THRESHOLD = 0.85
