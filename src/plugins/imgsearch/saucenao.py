"""SauceNAO reverse image search with its own 0-100 similarity scale."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.core.http import HttpRequestError, http_post

from .models import (
    SearchResult,
    SourceOutcome,
    first_text,
    image_filename,
    number_value,
)

if TYPE_CHECKING:
    from .config import Config


def _parse_response(payload: object, threshold: float) -> SourceOutcome:
    if not isinstance(payload, dict):
        raise HttpRequestError("SauceNAO 返回数据异常")

    header = payload.get("header")
    if isinstance(header, dict) and number_value(header.get("status")) not in {None, 0}:
        message = first_text(header, "message") or "上游请求失败"
        raise HttpRequestError(f"SauceNAO: {message}")

    outcome = SourceOutcome()
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        return outcome
    for raw in raw_results:
        if not isinstance(raw, dict):
            continue
        result_header = raw.get("header")
        data = raw.get("data")
        if not isinstance(result_header, dict) or not isinstance(data, dict):
            continue
        similarity = number_value(result_header.get("similarity"))
        if similarity is None or similarity >= threshold:
            outcome.results.append(
                SearchResult(
                    source=first_text(data, "source") or "SauceNAO",
                    similarity=similarity,
                    title=first_text(data, "title", "eng_name", "jp_name"),
                    author=first_text(
                        data, "member_name", "author_name", "creator", "author"
                    ),
                    url=first_text(data, "ext_urls", "source_url", "url"),
                    thumbnail=first_text(result_header, "thumbnail"),
                )
            )
    return outcome


class SauceNaoClient:
    def __init__(self, config: Config) -> None:
        self._config = config

    async def search(self, image: bytes, content_type: str) -> SourceOutcome:
        params: dict[str, str | int] = {
            "output_type": 2,
            "numres": self._config.imgsearch_result_limit,
            "db": 999,
        }
        if self._config.imgsearch_saucenao_api_key:
            params["api_key"] = self._config.imgsearch_saucenao_api_key
        response = await http_post(
            "https://saucenao.com/search.php",
            params=params,
            files={"file": (image_filename(content_type), image, content_type)},
            proxy=self._config.proxy,
            timeout=self._config.imgsearch_timeout,
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise HttpRequestError("SauceNAO 返回了非 JSON 响应") from exc
        return _parse_response(payload, self._config.imgsearch_similarity_threshold)
