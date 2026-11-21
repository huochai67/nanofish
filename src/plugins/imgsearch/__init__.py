import asyncio
import base64
import io
from typing import Any

from nonebot import logger, on_command, require
from nonebot.adapters.onebot.v11 import Bot, MessageEvent
from nonebot.adapters.onebot.v11.message import Message
from nonebot.exception import FinishedException
from nonebot.plugin import PluginMetadata
from PIL import Image, ImageOps

from src.plugin_config import get_yaml_plugin_config

from .config import Config
from .models import (
    SearchResult,
    SourceOutcome,
    first_text,
    image_filename,
    number_value,
)
from .soutubot import SoutubotClient

require("acl")
require("app")
require("utils")
from ..acl import (
    QuotaDefaults,
    Role,
    check_quota,
    consume_quota,
    register_command,
    require_command,
)
from ..app import app_imgsearch_image_cq
from ..utils import (
    HttpRequestError,
    finish_processing_reply,
    get_first_image,
    get_reply,
    http_get,
    http_post,
    reply_to_event,
    send_processing_reply,
)

__plugin_meta__ = PluginMetadata(
    name="imgsearch",
    description="SauceNAO 与 Soutubot 反向图片搜索",
    usage="/imgsearch 后附图，或回复一张图片后发送 /imgsearch",
    config=Config,
)

config: Config = get_yaml_plugin_config(Config, "imgsearch")

register_command("imgsearch", default_role=Role.USER, quota=QuotaDefaults())
imgsearch = on_command(
    "imgsearch",
    priority=10,
    block=True,
    permission=require_command("imgsearch"),
)

_PREVIEW_MAX_SIDE = 384
_PREVIEW_MAX_PIXELS = 64_000_000


def _preview_data_url(image: bytes) -> str:
    """Create a compact preview for the screenshot without changing search input."""
    try:
        with Image.open(io.BytesIO(image)) as source:
            if source.width * source.height > _PREVIEW_MAX_PIXELS:
                logger.warning("imgsearch preview skipped: image has too many pixels")
                return ""
            preview = ImageOps.exif_transpose(source)
            preview.thumbnail((_PREVIEW_MAX_SIDE, _PREVIEW_MAX_SIDE))
            if preview.mode != "RGB":
                background = Image.new("RGB", preview.size, "white")
                if preview.mode == "RGBA":
                    background.paste(preview, mask=preview.getchannel("A"))
                else:
                    background.paste(preview.convert("RGB"))
                preview = background
            output = io.BytesIO()
            preview.save(output, format="JPEG", quality=82, optimize=True)
    except (OSError, ValueError) as e:
        logger.warning("imgsearch preview generation failed: {}", e)
        return ""
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


async def _resolve_image_url(bot: Bot, event: MessageEvent) -> str | None:
    direct = get_first_image(event.original_message)
    if direct:
        return direct

    reply = await get_reply(bot=bot, msg=event.original_message)
    if not reply:
        return None
    raw = reply.get("raw_message")
    return get_first_image(Message(raw)) if raw else None


async def _download_image(url: str) -> tuple[bytes, str]:
    response = await http_get(url, proxy=config.proxy, timeout=config.imgsearch_timeout)
    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip()
    if not content_type.startswith("image/"):
        raise ValueError("消息图片不是有效的图片文件")
    content_length = response.headers.get("content-length")
    if content_length and int(content_length) > config.imgsearch_max_file_size:
        raise ValueError("图片超过大小限制")
    if len(response.content) > config.imgsearch_max_file_size:
        raise ValueError("图片超过大小限制")
    return response.content, content_type


class SauceNaoClient:
    """SauceNAO reverse image search (independent score scale, 0-100)."""

    async def search(self, image: bytes, content_type: str) -> SourceOutcome:
        params: dict[str, str | int] = {
            "output_type": 2,
            "numres": config.imgsearch_result_limit,
            "db": 999,
        }
        if config.imgsearch_saucenao_api_key:
            params["api_key"] = config.imgsearch_saucenao_api_key
        response = await http_post(
            "https://saucenao.com/search.php",
            params=params,
            files={"file": (image_filename(content_type), image, content_type)},
            proxy=config.proxy,
            timeout=config.imgsearch_timeout,
        )
        try:
            payload = response.json()
        except ValueError as e:
            raise HttpRequestError("SauceNAO 返回了非 JSON 响应") from e
        if not isinstance(payload, dict):
            raise HttpRequestError("SauceNAO 返回数据异常")

        header = payload.get("header")
        status = (
            number_value(header.get("status")) if isinstance(header, dict) else None
        )
        if isinstance(header, dict) and status not in {None, 0.0}:
            message = first_text(header, "message") or "上游请求失败"
            raise HttpRequestError(f"SauceNAO: {message}")

        results: list[SearchResult] = []
        raw_results = payload.get("results")
        if not isinstance(raw_results, list):
            return SourceOutcome()
        for raw in raw_results:
            if not isinstance(raw, dict):
                continue
            result_header = raw.get("header")
            result_data = raw.get("data")
            if not isinstance(result_header, dict) or not isinstance(result_data, dict):
                continue
            results.append(
                SearchResult(
                    source=first_text(result_data, "source") or "SauceNAO",
                    similarity=number_value(result_header.get("similarity")),
                    title=first_text(result_data, "title", "eng_name", "jp_name"),
                    author=first_text(
                        result_data,
                        "member_name",
                        "author_name",
                        "creator",
                        "author",
                    ),
                    url=first_text(result_data, "ext_urls", "source_url", "url"),
                    thumbnail=first_text(result_header, "thumbnail"),
                )
            )
        threshold = config.imgsearch_similarity_threshold
        return SourceOutcome(
            results=[
                result
                for result in results
                if result.similarity is None or result.similarity >= threshold
            ]
        )


class ImageSearchClient:
    def __init__(self) -> None:
        self._saucenao = SauceNaoClient()
        self._soutubot = SoutubotClient(config)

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
        return results[: config.imgsearch_result_limit], errors, notes


search_client = ImageSearchClient()


def _format_results(
    results: list[SearchResult], errors: list[str], notes: list[str]
) -> str:
    lines = ["搜图结果"]
    for index, result in enumerate(results, start=1):
        similarity = (
            f" {result.similarity:.2f}%" if result.similarity is not None else ""
        )
        lines.append(f"{index}. [{result.source}]{similarity}")
        if result.title:
            lines.append(f"标题: {result.title}")
        if result.detail:
            lines.append(result.detail)
        if result.author:
            lines.append(f"作者: {result.author}")
        if result.url:
            lines.append(result.url)
    lines.extend(notes)
    if errors:
        lines.append("失败来源: " + "；".join(errors))
    return "\n".join(lines)


def _build_payload(
    image: bytes,
    results: list[SearchResult],
    errors: list[str],
    notes: list[str],
) -> dict[str, Any]:
    return {
        "image": _preview_data_url(image),
        "results": [
            {
                "source": result.source,
                "similarity": result.similarity,
                "title": result.title,
                "author": result.author,
                "url": result.url,
                "thumbnail": result.thumbnail,
                "detail": result.detail,
            }
            for result in results
        ],
        "errors": errors,
        "notes": notes,
    }


@imgsearch.handle()
async def handle_imgsearch(bot: Bot, event: MessageEvent) -> None:
    quota = check_quota(event, "imgsearch")
    if not quota.allowed:
        await imgsearch.finish(reply_to_event(event, quota.message or "额度不足"))
        return

    image_url = await _resolve_image_url(bot, event)
    if not image_url:
        await imgsearch.finish(
            reply_to_event(
                event, "用法: /imgsearch 后附图，或回复一张图片后发送 /imgsearch"
            )
        )
        return

    processing = await send_processing_reply(imgsearch, bot, event, "正在搜图，请稍候…")
    try:
        image, content_type = await _download_image(image_url)
        quota = consume_quota(event, "imgsearch")
        if not quota.allowed:
            await finish_processing_reply(
                imgsearch,
                processing,
                event,
                quota.message or "额度不足",
            )
            return
        results, errors, notes = await search_client.search(image, content_type)
        if not results and not errors and not notes:
            await finish_processing_reply(
                imgsearch,
                processing,
                event,
                "未找到匹配结果",
            )
            return
        try:
            result_image = await app_imgsearch_image_cq(
                _build_payload(image, results, errors, notes)
            )
        except FinishedException:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("imgsearch result page screenshot failed")
            await finish_processing_reply(
                imgsearch,
                processing,
                event,
                _format_results(results, errors, notes),
            )
            return
        await finish_processing_reply(imgsearch, processing, event, result_image)
    except FinishedException:
        raise
    except (HttpRequestError, ValueError) as e:
        logger.warning("imgsearch request error: {}", e)
        await finish_processing_reply(imgsearch, processing, event, str(e))
    except Exception:  # noqa: BLE001
        logger.exception("imgsearch unexpected error")
        await finish_processing_reply(
            imgsearch,
            processing,
            event,
            "搜图失败，请稍后重试",
        )
