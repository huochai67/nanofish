"""Render reverse image search results as a screenshot or a text reply."""

from __future__ import annotations

import asyncio
import base64
import io
from typing import TYPE_CHECKING

from nonebot import logger
from nonebot.exception import FinishedException
from PIL import Image, ImageOps

from src.adapters.render import render_message

if TYPE_CHECKING:
    from nonebot.adapters.onebot.v11 import Message

    from .models import SearchResult

_PREVIEW_MAX_SIDE = 384
_PREVIEW_MAX_PIXELS = 64_000_000


def _preview_data_url(image: bytes) -> str:
    """Create a compact preview without changing search input."""
    try:
        with Image.open(io.BytesIO(image)) as source:
            if source.width * source.height > _PREVIEW_MAX_PIXELS:
                logger.warning("imgsearch preview skipped: image has too many pixels")
                return ""
            preview = ImageOps.exif_transpose(source)
            preview.thumbnail((_PREVIEW_MAX_SIDE, _PREVIEW_MAX_SIDE))
            if preview.mode == "RGBA":
                background = Image.new("RGB", preview.size, "white")
                background.paste(preview, mask=preview.getchannel("A"))
                preview = background
            elif preview.mode != "RGB":
                preview = preview.convert("RGB")
            output = io.BytesIO()
            preview.save(output, format="JPEG", quality=82, optimize=True)
    except (OSError, ValueError) as exc:
        logger.warning("imgsearch preview generation failed: {}", exc)
        return ""
    encoded = base64.b64encode(output.getbuffer()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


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


async def render_results(
    image: bytes,
    results: list[SearchResult],
    errors: list[str],
    notes: list[str],
) -> Message | str:
    if not results and not errors and not notes:
        return "未找到匹配结果"
    try:
        return await render_message(
            "imgsearch",
            {
                "image": await asyncio.to_thread(_preview_data_url, image),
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
            },
        )
    except FinishedException:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("imgsearch result page screenshot failed")
        return _format_results(results, errors, notes)
