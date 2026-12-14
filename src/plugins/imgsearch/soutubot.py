"""Soutubot (搜图Bot酱) reverse image search: request and tolerant schema 2.2 parsing.

The site exposes an unsigned multipart endpoint::

    POST https://soutubot.moe/api/search
    fields: file / factor / metadata_mode / top_k

Responses follow ``schema_version 2.2``. A hit carries ``score`` plus
``path_segments``; an empty segment list means "no match". Metadata is nested per
segment (``metadata.title`` / ``metadata.creators`` / ``metadata.tags``), so every
field is read defensively: a missing key never aborts the whole response.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nonebot import logger

from src.core.cloudscraper import CloudScraperClient
from src.core.http import HttpRequestError

from .models import (
    SearchResult,
    SourceOutcome,
    first_text,
    image_filename,
    number_value,
    text_value,
)

if TYPE_CHECKING:
    from .config import Config

BASE_URL = "https://soutubot.moe"
SEARCH_URL = f"{BASE_URL}/api/search"

# Frontend confidence thresholds (soutubot's own renderResults logic).
CONFIDENCE_THRESHOLD_STRICT = 35.0  # factor == "1.4"
CONFIDENCE_THRESHOLD_NORMAL = 45.0  # any other factor
# Score floor separating the main result tier from the low-score tail.
MAIN_TIER_THRESHOLD = 28.0

SOURCE_NAMES: dict[str, str] = {
    "nhentai": "NH本子",
    "ehentai": "E站",
    "jmcomic": "禁漫",
    "manhuacat": "漫画猫",
    "gelbooru": "Gelbooru",
    "yande": "Yande.re",
    "panda": "熊猫图库",
    "zerochan": "Zerochan",
    "pixiv": "Pixiv",
    "danbooru": "Danbooru",
    "konachan": "Konachan",
    "safebooru": "Safebooru",
}

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_HTTP_FORBIDDEN = 403


def normalize_factor(value: Any) -> str:
    """Map the configured factor onto the two modes the endpoint accepts."""
    return "1.4" if str(value).strip().startswith("1.4") else "1.2"


def confidence_threshold(factor: Any) -> float:
    return (
        CONFIDENCE_THRESHOLD_STRICT
        if normalize_factor(factor) == "1.4"
        else CONFIDENCE_THRESHOLD_NORMAL
    )


def source_display_name(source_key: str) -> str:
    return SOURCE_NAMES.get(source_key.casefold(), source_key or "Soutubot")


def _title(metadata: dict[str, Any]) -> str:
    title = metadata.get("title")
    if isinstance(title, str):
        return title.strip()
    if isinstance(title, dict):
        alias = (
            text_value(title.get("japanese_or_alias"))
            or text_value(title.get("primary"))
            or text_value(title.get("romanized"))
        )
        if alias:
            return alias
    work_title = text_value(metadata.get("work_title"))
    if work_title:
        return work_title
    # Booru posts carry no title; their works/characters tags identify the art.
    tags = metadata.get("tags")
    if isinstance(tags, dict):
        parts = [_first_name(tags.get(key)) for key in ("works", "characters")]
        return " · ".join(part for part in parts if part)
    return ""


def _first_name(value: Any) -> str:
    if isinstance(value, list):
        for item in value:
            name = _first_name(item)
            if name:
                return name
        return ""
    if isinstance(value, dict):
        return text_value(value.get("name")) or text_value(value.get("text"))
    return text_value(value)


def _author(metadata: dict[str, Any]) -> str:
    author = _first_name(metadata.get("creators"))
    if author:
        return author
    tags = metadata.get("tags")
    if isinstance(tags, dict):
        return _first_name(tags.get("artists"))
    return ""


def _result_url(segment: dict[str, Any], metadata: dict[str, Any]) -> str:
    direct = first_text(segment, "page_url", "chapter_url", "source_url")
    if direct:
        return direct
    for key in ("source", "post"):
        nested = metadata.get(key)
        if isinstance(nested, dict):
            url = text_value(nested.get("url")) or text_value(nested.get("post_url"))
            if url:
                return url
    pixiv_id = text_value(metadata.get("pixiv_id"))
    return f"https://www.pixiv.net/artworks/{pixiv_id}" if pixiv_id else ""


def _detail(segment: dict[str, Any], metadata: dict[str, Any]) -> str:
    parts: list[str] = []
    page_no = segment.get("page_no")
    if isinstance(page_no, int) and page_no > 0:
        parts.append(f"第{page_no}页")
    chapter_no = text_value(segment.get("chapter_no"))
    if chapter_no:
        parts.append(f"第{chapter_no}话")
    rating = text_value(metadata.get("rating")) or text_value(segment.get("rating"))
    if rating:
        parts.append(f"评级 {rating}")
    return " · ".join(parts)


def _segment_result(segment: dict[str, Any], score: float | None) -> SearchResult:
    metadata = segment.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    source_key = text_value(segment.get("source_key"))
    source = metadata.get("source")
    if not source_key and isinstance(source, dict):
        source_key = text_value(source.get("key"))
    return SearchResult(
        source=source_display_name(source_key),
        similarity=score,
        title=_title(metadata),
        author=_author(metadata),
        url=_result_url(segment, metadata),
        thumbnail=text_value(segment.get("thumbnail_url")),
        detail=_detail(segment, metadata),
    )


def _parse_results(raw_results: list[Any]) -> list[SearchResult]:
    collected: list[SearchResult] = []
    for raw in raw_results:
        if not isinstance(raw, dict):
            continue
        segments = raw.get("path_segments")
        if not isinstance(segments, list):
            continue
        score = number_value(raw.get("score"))
        collected.extend(
            _segment_result(segment, score)
            for segment in segments
            if isinstance(segment, dict)
        )
    return collected


def parse_soutubot_response(
    payload: Any,
    *,
    factor: Any,
    min_score: float = MAIN_TIER_THRESHOLD,
) -> SourceOutcome:
    """Convert a schema 2.2 payload into flat results; never raises on bad fields."""
    if not isinstance(payload, dict):
        return SourceOutcome(notes=["Soutubot 返回数据异常"])

    notes: list[str] = []
    raw_warnings = payload.get("warnings")
    if isinstance(raw_warnings, list):
        notes.extend(filter(None, (text_value(item) for item in raw_warnings)))

    status = text_value(payload.get("status")).casefold()
    if payload.get("partial") is True or status == "partial":
        notes.append("Soutubot 返回了部分结果，命中可能不完整")

    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        error_detail = text_value(payload.get("detail"))
        return SourceOutcome(notes=[*notes, error_detail or "Soutubot 返回数据异常"])

    collected = _parse_results(raw_results)
    collected.sort(
        key=lambda item: (item.similarity is not None, item.similarity or 0.0),
        reverse=True,
    )
    results = [
        item
        for item in collected
        if item.similarity is None or item.similarity >= min_score
    ]
    threshold = confidence_threshold(factor)
    if results and all(
        item.similarity is None or item.similarity < threshold for item in results
    ):
        notes.append(f"Soutubot 最佳相似度低于置信阈值（{threshold:.0f}），仅供参考")
    return SourceOutcome(results=results, notes=notes)


class SoutubotClient:
    """Soutubot search backed by the shared Cloudflare-aware HTTP client."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._client = CloudScraperClient(
            proxy=config.proxy,
            headers={"user-agent": USER_AGENT},
            debug_name="Soutubot",
        )

    async def search(self, image: bytes, content_type: str) -> SourceOutcome:
        factor = normalize_factor(self._config.imgsearch_soutubot_factor)
        top_k = self._config.imgsearch_soutubot_top_k
        logger.info(
            "[Soutubot] search: factor={} top_k={} image_bytes={} content_type={}",
            factor,
            top_k,
            len(image),
            content_type,
        )
        try:
            response = await self._client.post(
                SEARCH_URL,
                data={
                    "factor": factor,
                    "metadata_mode": "display",
                    "top_k": str(top_k),
                },
                files={"file": (image_filename(content_type), image, content_type)},
                timeout=self._config.imgsearch_timeout,
            )
        except HttpRequestError as e:
            if e.status == _HTTP_FORBIDDEN:
                raise HttpRequestError(
                    "Soutubot 要求 Cloudflare 浏览器验证，暂时不可用",
                    status=e.status,
                ) from e
            raise

        try:
            payload = response.json()
        except ValueError as e:
            raise HttpRequestError(
                "Soutubot 返回了非 JSON 响应（可能被 Cloudflare 拦截或接口已变更）"
            ) from e
        return parse_soutubot_response(
            payload,
            factor=factor,
            min_score=self._config.imgsearch_soutubot_min_score,
        )
