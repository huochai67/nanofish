"""Resolve prompts, run serialized Hermes turns, and persist reply mappings."""

from __future__ import annotations

import asyncio
from itertools import chain
from typing import TYPE_CHECKING, Any
from weakref import WeakValueDictionary

from nonebot import logger

from .client import (
    HermesBusyError,
    HermesClient,
    HermesError,
    HermesSessionNotFoundError,
    normalize_profile,
)
from .reference import collect_current_attachments, collect_reference

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from nonebot.adapters.onebot.v11 import Bot, MessageEvent

    from .client import ChatResult
    from .config import Config
    from .reference import ReferenceContext
    from .store import AgentStore

_TITLE_MAX_CHARS = 80
EMPTY_REPLY = "（Hermes 未返回文本内容）"


def build_message_content(
    reference: ReferenceContext,
    message: str,
) -> str | list[dict[str, Any]]:
    text = reference.render()
    if message:
        text = f"{text}\n\n{message}" if text else message
    if not reference.images and not reference.current_images:
        return text
    parts: list[dict[str, Any]] = []
    if text.strip():
        parts.append({"type": "text", "text": text})
    parts.extend(
        {"type": "image_url", "image_url": {"url": image.data_url}}
        for image in chain(reference.images, reference.current_images)
    )
    return parts


def _session_title(message: str, reference: ReferenceContext) -> str:
    source = message.strip()
    if not source:
        parts = chain(reference.text_parts, reference.current_text_parts)
        source = next((part for part in parts if part.strip()), "")
    source = " ".join(source.split())
    return source[:_TITLE_MAX_CHARS] or "QQ /agent"


class AgentService:
    def __init__(self, config: Config, store: AgentStore) -> None:
        self.config = config
        self.store = store
        self.client = HermesClient(config)
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    async def command_context(
        self,
        bot: Bot,
        event: MessageEvent,
        scope: str,
        profile_arg: str | None,
    ) -> ReferenceContext:
        quoted = await collect_reference(
            bot, event, self.store, self.config, scope=scope
        )
        current = await collect_current_attachments(bot, event, self.config)
        current.profile = normalize_profile(
            profile_arg or self.config.agent_default_profile
        )
        if quoted.session_id is not None:
            # The last assistant answer is already in Hermes' history.
            if profile_arg is None:
                current.profile = quoted.profile or current.profile
            if profile_arg is None or current.profile == quoted.profile:
                current.session_id = quoted.session_id
            return current

        current.failed = quoted.failed
        current.text_parts = quoted.text_parts
        current.images = quoted.images
        allowed = max(0, self.config.agent_max_attachments - len(current.images))
        del current.current_images[allowed:]
        return current

    async def _create_session(self, profile: str, title: str) -> str:
        try:
            return await self.client.create_session(profile, title)
        except HermesError as exc:
            if exc.code != "invalid_title":
                raise
            logger.info("[hermes_agent] title conflict; creating session without title")
            return await self.client.create_session(profile, None)

    async def _chat_locked(
        self,
        session_id: str,
        profile: str,
        content: str | list[dict[str, Any]],
    ) -> ChatResult:
        lock = self._locks.get(session_id)
        if lock is None:
            lock = self._locks[session_id] = asyncio.Lock()
        try:
            await asyncio.wait_for(
                lock.acquire(), timeout=self.config.agent_lock_timeout
            )
        except TimeoutError as exc:
            msg = "该会话正在处理上一条消息，请稍后再试"
            raise HermesBusyError(msg) from exc
        try:
            return await self.client.chat(
                profile=profile, session_id=session_id, message=content
            )
        finally:
            lock.release()

    async def run_turn(
        self,
        bot: Bot,
        event: MessageEvent,
        scope: str,
        message: str,
        reference: ReferenceContext,
        send: Callable[[str], Awaitable[list[str]]],
    ) -> None:
        profile = reference.profile
        session_id = reference.session_id
        content = build_message_content(reference, message)
        if session_id is None:
            session_id = await self._create_session(
                profile, _session_title(message, reference)
            )
        try:
            result = await self._chat_locked(session_id, profile, content)
        except HermesSessionNotFoundError:
            logger.info(
                "[hermes_agent] session {} disappeared; starting a new session",
                session_id,
            )
            session_id = await self._create_session(
                profile, _session_title(message, reference)
            )
            result = await self._chat_locked(session_id, profile, content)

        await self.store.register_session(
            session_id=result.session_id,
            profile=profile,
            scope=scope,
            owner_id=int(event.user_id),
        )
        full_content = result.content.strip() or EMPTY_REPLY
        sent = await send(full_content)
        user_content = message or reference.render() or "[附件]"
        await self.store.record_messages(
            bot_id=str(bot.self_id),
            session_id=result.session_id,
            profile=profile,
            scope=scope,
            messages=[
                (str(event.message_id), "user", user_content),
                *((message_id, "assistant", full_content) for message_id in sent),
            ],
        )
        logger.info(
            "[hermes_agent] profile={} session={} status={} chunks={}",
            profile or "default",
            result.session_id,
            result.status,
            len(sent),
        )
