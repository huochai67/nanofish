"""OneBot command and quota handling for reverse image search."""

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, Message, MessageEvent
from nonebot.exception import FinishedException

from src.adapters.onebot import (
    finish_processing_reply,
    get_first_image,
    get_reply,
    reply_to_event,
    send_processing_reply,
)
from src.core.config import get_yaml_plugin_config
from src.core.http import HttpRequestError

from ..acl import (
    QuotaDefaults,
    Role,
    check_quota,
    consume_quota,
    register_command,
    require_command,
)
from .config import Config
from .presentation import render_results
from .service import ImageSearchClient

register_command("imgsearch", default_role=Role.USER, quota=QuotaDefaults())
imgsearch = on_command(
    "imgsearch",
    priority=10,
    block=True,
    permission=require_command("imgsearch"),
)
search_client = ImageSearchClient(get_yaml_plugin_config(Config, "imgsearch"))


async def _resolve_image_url(bot: Bot, event: MessageEvent) -> str | None:
    direct = get_first_image(event.original_message)
    if direct:
        return direct

    reply = await get_reply(bot=bot, msg=event.original_message)
    if not reply:
        return None
    raw = reply.get("raw_message")
    return get_first_image(Message(raw)) if raw else None


async def _search(event: MessageEvent, image_url: str) -> Message | str:
    image, content_type = await search_client.download_image(image_url)
    quota = await consume_quota(event, "imgsearch")
    if not quota.allowed:
        return quota.message or "额度不足"
    results, errors, notes = await search_client.search(image, content_type)
    return await render_results(image, results, errors, notes)


@imgsearch.handle()
async def handle_imgsearch(bot: Bot, event: MessageEvent) -> None:
    quota = await check_quota(event, "imgsearch")
    if not quota.allowed:
        await imgsearch.finish(reply_to_event(event, quota.message or "额度不足"))

    image_url = await _resolve_image_url(bot, event)
    if not image_url:
        await imgsearch.finish(
            reply_to_event(
                event, "用法: /imgsearch 后附图，或回复一张图片后发送 /imgsearch"
            )
        )

    processing = await send_processing_reply(imgsearch, bot, event, "正在搜图，请稍候…")
    try:
        reply = await _search(event, image_url)
    except FinishedException:
        raise
    except (HttpRequestError, ValueError) as exc:
        logger.warning("imgsearch request error: {}", exc)
        reply = str(exc)
    except Exception:  # noqa: BLE001
        logger.exception("imgsearch unexpected error")
        reply = "搜图失败，请稍后重试"
    await finish_processing_reply(imgsearch, processing, event, reply)
