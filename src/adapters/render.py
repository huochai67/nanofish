from typing import Any, Literal

from nonebot.adapters.onebot.v11 import Message, MessageSegment

from src.services.renderer import render


async def render_message(
    template: Literal["chat", "eh", "imgsearch"], data: dict[str, Any]
) -> Message:
    return Message(MessageSegment.image(await render(template, data)))
