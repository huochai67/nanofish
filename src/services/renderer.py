"""Internal rendering protocol. No user-supplied navigation URLs or proxies."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any, Literal

import httpx
from nonebot import get_plugin_config, logger
from pydantic import BaseModel, Field

Template = Literal["chat", "eh", "imgsearch", "parser"]


class RendererConfig(BaseModel):
    app_api_base: str = "http://127.0.0.1:3000"
    app_page_timeout_ms: int = Field(default=30_000, gt=0)
    app_debug_frontend_payload: bool = False
    app_debug_payload_dir: Path = Path(".cache/app-debug")


class RenderError(RuntimeError):
    """Caller should fall back to the original text, not retry the whole command."""


def _dump_payload(directory: Path, template: Template, data: dict[str, Any]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{template}-{uuid.uuid4().hex}.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    logger.info("前端截图调试参数已保存: {}", path)


async def render(template: Template, data: dict[str, Any]) -> bytes:
    config = get_plugin_config(RendererConfig)
    if config.app_debug_frontend_payload:
        await asyncio.to_thread(
            _dump_payload, config.app_debug_payload_dir, template, data
        )
    base = config.app_api_base.rstrip("/")
    if not base:
        raise RenderError("未配置截图服务")
    # The renderer deadline includes queueing; allow a little time for transport.
    try:
        async with httpx.AsyncClient(
            trust_env=False, timeout=config.app_page_timeout_ms / 1000 + 2
        ) as client:
            response = await client.post(f"{base}/api/render/{template}", json=data)
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise RenderError(f"截图服务请求失败: {exc}") from exc
    expected = "image/png" if template == "parser" else "image/jpeg"
    if (
        response.headers.get("content-type", "").partition(";")[0] != expected
        or not response.content
    ):
        raise RenderError("截图服务返回了无效图片")
    return response.content
