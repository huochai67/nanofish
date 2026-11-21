"""Shared result model and defensive readers for reverse image search payloads."""

from __future__ import annotations

import mimetypes
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class SearchResult:
    source: str
    similarity: float | None
    title: str
    author: str
    url: str
    thumbnail: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class SourceOutcome:
    """One provider's results plus user-facing notes (partial results, warnings)."""

    results: list[SearchResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def text_value(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def first_text(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, list):
            value = next((item for item in value if isinstance(item, str)), None)
        text = text_value(value)
        if text:
            return text
    return ""


def number_value(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def image_filename(content_type: str) -> str:
    extension = mimetypes.guess_extension(content_type) or ".jpg"
    return f"image{extension}"
