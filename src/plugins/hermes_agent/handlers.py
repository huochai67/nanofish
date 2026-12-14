"""OneBot entry points for explicit /agent commands and automatic follow-ups."""

import re
from functools import partial
from pathlib import Path

import nonebot_plugin_localstore as localstore
from nonebot import get_driver, logger, on_command, on_message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageEvent
from nonebot.matcher import Matcher
from nonebot.params import CommandArg

from src.adapters.onebot import (
    ProcessingReply,
    finish_processing_reply,
    get_plaintext,
    get_replyid,
    reply_to_event,
    send_processing_reply,
)
from src.core.config import get_yaml_plugin_config

from ..acl import QuotaDefaults, Role, consume_quota, register_command, require_command
from .client import HermesError, normalize_profile, valid_profile
from .config import Config
from .presentation import error_message, send_reply
from .reference import (
    ReferenceContext,
    collect_current_attachments,
    lookup_session_reply,
)
from .service import AgentService
from .store import AgentStore

_PROFILE_ARG = re.compile(
    r"^@([A-Za-z0-9][A-Za-z0-9_.-]{0,63})(?:\s+|$)(.*)$",
    re.DOTALL,
)
_ATTACHMENT_TYPES = {"image", "file", "record", "video", "forward"}
_PROCESSING = "Hermes 正在处理，请稍候…"

register_command("agent", default_role=Role.USER, quota=QuotaDefaults())
agent = on_command(
    "agent",
    priority=10,
    block=True,
    permission=require_command("agent"),
)
agent_reply = on_message(
    priority=11,
    block=True,
    permission=require_command("agent"),
)


def _create_service() -> AgentService:
    config = get_yaml_plugin_config(Config, "agent")
    path = (
        Path(config.agent_db_path).expanduser()
        if config.agent_db_path
        else localstore.get_plugin_data_file("agent.sqlite3")
    )
    return AgentService(config, AgentStore(path))


service = _create_service()


def parse_agent_args(arg: Message) -> tuple[str | None, str]:
    """Split an optional leading ``@profile`` from the command argument."""
    text = get_plaintext(arg).strip()
    match = _PROFILE_ARG.match(text)
    if match is None:
        return None, text
    return match.group(1), match.group(2).strip()


def event_scope(event: MessageEvent) -> str:
    if isinstance(event, GroupMessageEvent):
        return f"group:{event.group_id}"
    return f"private:{event.user_id}"


def _has_attachment(message: Message) -> bool:
    return any(segment.type in _ATTACHMENT_TYPES for segment in message)


def _is_command_text(text: str) -> bool:
    return any(
        prefix and text.startswith(prefix)
        for prefix in get_driver().config.command_start
    )


async def _run_turn(
    matcher: type[Matcher],
    bot: Bot,
    event: MessageEvent,
    scope: str,
    message: str,
    reference: ReferenceContext,
    processing: ProcessingReply,
) -> None:
    send = partial(send_reply, matcher, event, service.config.agent_outgoing_max_chars)
    try:
        await service.run_turn(bot, event, scope, message, reference, send)
    except HermesError as exc:
        await matcher.send(reply_to_event(event, error_message(exc, reference.profile)))
    except Exception:  # noqa: BLE001
        logger.exception("[hermes_agent] unexpected failure")
        await matcher.send(reply_to_event(event, "Hermes 请求失败，请稍后重试。"))
    finally:
        await processing.retract()
    await matcher.finish()


@agent.handle()
async def handle_agent(
    bot: Bot,
    event: MessageEvent,
    arg: Message = CommandArg(),
) -> None:
    if not service.config.agent_api_key and not service.config.agent_profiles:
        await agent.finish(
            "Hermes Agent 未配置：请在 config.yaml 的 agent.agent_api_key "
            "填入 API Key。",
        )

    profile_arg, message = parse_agent_args(arg)
    if profile_arg is not None and not valid_profile(profile_arg):
        await agent.finish(
            "profile 名称无效：仅允许字母、数字、点、下划线和连字符。",
        )
    reply_id = get_replyid(event.original_message)
    if not message and reply_id is None and not _has_attachment(event.original_message):
        await agent.finish(
            "用法：/agent [@profile] <消息>（可引用一条消息附加文本或文件）",
        )

    quota = await consume_quota(event, "agent")
    if not quota.allowed:
        await agent.finish(quota.message or "请求过于频繁，请稍后再试")

    processing = await send_processing_reply(agent, bot, event, _PROCESSING)
    scope = event_scope(event)
    try:
        reference = await service.command_context(bot, event, scope, profile_arg)
    except Exception:  # noqa: BLE001
        logger.exception("[hermes_agent] failed to prepare reference")
        await finish_processing_reply(
            agent, processing, event, "读取引用消息失败，请稍后重试。"
        )
    if not message and not reference.has_content:
        reason = (
            "无法读取引用的消息（可能已撤回或过期）。"
            if reference.failed
            else "请提供消息内容，或附带图片/文件。"
        )
        await finish_processing_reply(agent, processing, event, reason)
    await _run_turn(agent, bot, event, scope, message, reference, processing)


def _followup_text(event: MessageEvent) -> str | None:
    """An empty string is a valid attachment-only follow-up."""
    if not (service.config.agent_api_key or service.config.agent_profiles):
        return None
    message = event.original_message
    if get_replyid(message) is None:
        return None
    text = get_plaintext(message).strip()
    if _is_command_text(text) or (not text and not _has_attachment(message)):
        return None
    return text


@agent_reply.handle()
async def handle_agent_reply(bot: Bot, event: MessageEvent) -> None:
    text = _followup_text(event)
    if text is None:
        return

    scope = event_scope(event)
    try:
        record = await lookup_session_reply(bot, event, service.store, scope=scope)
    except Exception:  # noqa: BLE001
        logger.exception("[hermes_agent] failed to look up replied message")
        return
    if record is None:
        return

    quota = await consume_quota(event, "agent")
    if not quota.allowed:
        await agent_reply.send(
            reply_to_event(event, quota.message or "请求过于频繁，请稍后再试"),
        )
        return

    processing = await send_processing_reply(agent_reply, bot, event, _PROCESSING)
    try:
        reference = await collect_current_attachments(bot, event, service.config)
    except Exception:  # noqa: BLE001
        logger.exception("[hermes_agent] failed to collect current attachments")
        await processing.retract()
        await agent_reply.send(
            reply_to_event(event, "无法读取消息附件，请稍后重试。"),
        )
        return
    if not text and not reference.has_content:
        await processing.retract()
        return

    reference.profile = normalize_profile(record.profile)
    reference.session_id = record.session_id
    await _run_turn(agent_reply, bot, event, scope, text, reference, processing)
