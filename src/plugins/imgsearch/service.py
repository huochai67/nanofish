"""Download the query image and merge independent reverse search providers."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from src.core.http import HttpRequestError, http_get

from .saucenao import SauceNaoClient
from .soutubot import SoutubotClient

if TYPE_CHECKING:
    from .config import Config
    from .models import SearchResult


class ImageSearchClient:
    def __init__(self, config: Config) -> None:
        self._config = config
        self._saucenao = SauceNaoClient(config)
        self._soutubot = SoutubotClient(config)

    async def download_image(self, url: str) -> tuple[bytes, str]:
        response = await http_get(
            url, proxy=self._config.proxy, timeout=self._config.imgsearch_timeout
        )
        mime = response.headers.get("content-type", "")
        content_type = mime.partition(";")[0].strip()
        if not content_type.startswith("image/"):
            raise ValueError("消息图片不是有效的图片文件")
        content_length = response.headers.get("content-length")
        limit = self._config.imgsearch_max_file_size
        if (content_length and int(content_length) > limit) or len(
            response.content
        ) > limit:
            raise ValueError("图片超过大小限制")
        return response.content, content_type

    async def search(
        self,
        image: bytes,
        content_type: str,
    ) -> tuple[list[SearchResult], list[str], list[str]]:
        responses = await asyncio.gather(
            self._saucenao.search(image, content_type),
            self._soutubot.search(image, content_type),
            return_exceptions=True,
        )
        results: list[SearchResult] = []
        errors: list[str] = []
        notes: list[str] = []
        for source_name, response in zip(
            ("SauceNAO", "Soutubot"), responses, strict=True
        ):
            if isinstance(response, BaseException):
                message = (
                    response.message
                    if isinstance(response, HttpRequestError)
                    else str(response)
                )
                errors.append(f"{source_name}: {message or type(response).__name__}")
            else:
                results.extend(response.results)
                notes.extend(response.notes)
        results.sort(key=lambda item: item.similarity or -1, reverse=True)
        del results[self._config.imgsearch_result_limit :]
        return results, errors, notes
