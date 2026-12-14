"""Translate Hermes errors and send screenshot or chunked text replies."""

from __future__ import annotations

from typing import TYPE_CHECKING

from nonebot import logger

from src.adapters.onebot import reply_to_event
from src.adapters.render import render_message

from .client import (
    HermesAuthError,
    HermesBusyError,
    HermesMissingKeyError,
    HermesTimeoutError,
)
from .service import EMPTY_REPLY

if TYPE_CHECKING:
    from nonebot.adapters.onebot.v11 import MessageEvent
    from nonebot.matcher import Matcher

    from .client import HermesError


def split_text(text: str, limit: int) -> list[str]:
    """Split a final answer into QQ-sized chunks, preferring line boundaries."""
    text = text.strip()
    if not text:
        return [EMPTY_REPLY]
    limit = max(100, limit)
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    start = 0
    while len(text) - start > limit:
        end = start + limit
        cut = text.rfind("\n", start, end)
        if cut < start + limit // 2:
            cut = text.rfind(" ", start, end)
        if cut < start + limit // 2:
            cut = end
        chunk = text[start:cut].rstrip()
        if chunk:
            chunks.append(chunk)
        start = cut
        while start < len(text) and text[start] == "\n":
            start += 1
    tail = text[start:].strip()
    if tail:
        chunks.append(tail)
    return chunks


def _auth_message(exc: HermesAuthError, profile: str) -> str:
    if isinstance(exc, HermesMissingKeyError):
        if profile:
            return (
                f"未配置 Hermes Agent profile `{profile}` 的 API Key：请在 "
                f"config.yaml 的 agent.agent_profiles.{profile} 填入该 profile 的 "
                "API_SERVER_KEY。"
            )
        return (
            "未配置 Hermes Agent API Key：请在 config.yaml 的 "
            "agent.agent_api_key 填入 API Key。"
        )
    if profile:
        return (
            f"Hermes 拒绝了 profile `{profile}` 的请求（{exc.message}）。"
            f"请确认 agent.agent_profiles.{profile} 与 Hermes 该 profile 的 "
            "API_SERVER_KEY 一致。"
        )
    return f"Hermes 鉴权失败：{exc.message}。请检查 agent.agent_api_key。"


def error_message(exc: HermesError, profile: str) -> str:
    if isinstance(exc, HermesAuthError):
        return _auth_message(exc, profile)
    if isinstance(exc, HermesTimeoutError):
        return "Hermes 响应超时，请稍后重试。"
    if isinstance(exc, HermesBusyError):
        return "Hermes 当前繁忙或该会话正在处理，请稍后重试。"
    return exc.message


async def send_reply(
    matcher: type[Matcher],
    event: MessageEvent,
    limit: int,
    full_content: str,
) -> list[str]:
    chat_data = {
        "messages": [
            {
                "role": "assistant",
                "content": [{"type": "text", "text": full_content}],
            },
        ],
    }
    try:
        rendered = await render_message("chat", chat_data)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "[hermes_agent] chat screenshot failed ({}); falling back to text",
            exc,
        )
        replies = split_text(full_content, limit)
    else:
        replies = [rendered]

    sent: list[str] = []
    for reply in replies:
        response = await matcher.send(reply_to_event(event, reply))
        message_id = response.get("message_id") if isinstance(response, dict) else None
        if isinstance(message_id, int | str):
            sent.append(str(message_id))
    return sent
