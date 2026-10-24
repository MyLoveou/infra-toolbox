from __future__ import annotations

from typing import Any, Self

import httpx

from .errors import NovelsError
from .platforms import PLATFORMS


class NovelsApi:
    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        timeout: float = 30,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)

    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self.api_key} if self.api_key else {}

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            response = self._client.get(
                self.base_url + path,
                params=params,
                headers=self._headers(),
                timeout=self.timeout,
            )
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise NovelsError(f"infra API request failed: {exc}") from exc
        if not isinstance(data, dict):
            raise NovelsError("infra API returned a non-object response")
        return data

    def search(self, platform: str, keyword: str) -> list[dict[str, Any]]:
        config = PLATFORMS.get(platform)
        if not config:
            raise NovelsError(f"unknown platform: {platform}")
        params = {"q": keyword, **config["params"]}
        data = self._get(config["search"], params)
        if data.get("code") != 0:
            raise NovelsError(f"{config['label']} search failed: {data.get('message')}")
        items = data.get("data", {}).get("items", [])
        return items if isinstance(items, list) else []

    def book(self, platform: str, book_id: str) -> dict[str, Any]:
        config = PLATFORMS.get(platform)
        if not config or not config.get("book") or not book_id:
            return {}
        try:
            data = self._get(config["book"].format(book_id=book_id))
        except NovelsError:
            return {}
        if data.get("code") != 0:
            return {}
        value = data.get("data", {})
        return value if isinstance(value, dict) else {}

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
