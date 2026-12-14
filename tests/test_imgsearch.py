import asyncio
import base64
import io
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, patch

from PIL import Image

from src.plugins.imgsearch.config import Config
from src.plugins.imgsearch.models import SourceOutcome
from src.plugins.imgsearch.presentation import _preview_data_url, render_results
from src.plugins.imgsearch.saucenao import SauceNaoClient
from src.plugins.imgsearch.service import ImageSearchClient
from src.plugins.imgsearch.soutubot import (
    MAIN_TIER_THRESHOLD,
    SoutubotClient,
    confidence_threshold,
    normalize_factor,
    parse_soutubot_response,
    source_display_name,
)

if TYPE_CHECKING:
    from src.plugins.utils import CloudScraperClient

_SETUP_LINE = "第212页 · 评级 safe"
UPSTREAM_SCORE = 84.27


def _config(**overrides: Any) -> Config:
    return Config(imgsearch_saucenao_api_key="", **overrides)


def _segment(
    *,
    source_key: str = "nhentai",
    metadata: dict[str, Any] | None = None,
    page_no: int | None = 212,
    thumbnail: str | None = "https://img.example/t.webp",
    page_url: str | None = "https://nhentai.net/g/443172/212/",
) -> dict[str, Any]:
    return {
        "source_key": source_key,
        "page_no": page_no,
        "thumbnail_url": thumbnail,
        "page_url": page_url,
        "source_url": "https://nhentai.net/g/443172",
        "metadata": metadata
        if metadata is not None
        else {
            "title": {"primary": "Primary", "japanese_or_alias": "日本語タイトル"},
            "source": {"key": source_key, "url": "https://nhentai.net/g/443172"},
            "creators": [{"name": "artist name", "tag": "artist:artist name"}],
            "rating": "safe",
        },
    }


def _hit(score: float | None, segments: list[dict[str, Any]]) -> dict[str, Any]:
    return {"hit_id": "h", "score": score, "path_segments": segments}


def _soutubot_client(post: AsyncMock) -> SoutubotClient:
    client = SoutubotClient(_config())
    client._client = cast("CloudScraperClient", AsyncMock(post=post))
    return client


def test_soutubot_parses_schema_2_2_segments() -> None:
    outcome = parse_soutubot_response(
        {
            "schema_version": "2.2",
            "status": "ok",
            "partial": False,
            "results": [_hit(UPSTREAM_SCORE, [_segment()])],
        },
        factor=1.2,
    )

    assert len(outcome.results) == 1
    result = outcome.results[0]
    assert result.source == "NH本子"
    assert result.title == "日本語タイトル"
    assert result.author == "artist name"
    assert result.url == "https://nhentai.net/g/443172/212/"
    assert result.thumbnail == "https://img.example/t.webp"
    assert result.detail == _SETUP_LINE
    assert result.similarity is not None
    assert result.similarity == UPSTREAM_SCORE
    assert outcome.notes == []


def test_soutubot_treats_empty_path_segments_as_no_hit() -> None:
    outcome = parse_soutubot_response(
        {"results": [_hit(90.0, []), {"score": 90.0}]},
        factor=1.2,
    )

    assert outcome.results == []


def test_soutubot_filters_below_min_score_and_sorts() -> None:
    outcome = parse_soutubot_response(
        {
            "results": [
                _hit(20.0, [_segment(source_key="ehentai")]),
                _hit(55.0, [_segment(source_key="panda")]),
                _hit(31.0, [_segment(source_key="jmcomic")]),
            ]
        },
        factor=1.2,
    )

    assert [result.source for result in outcome.results] == ["熊猫图库", "禁漫"]
    assert MAIN_TIER_THRESHOLD == 28.0  # noqa: PLR2004 - upstream tier boundary


def test_soutubot_keeps_score_unknown_and_marks_low_confidence() -> None:
    outcome = parse_soutubot_response(
        {"results": [{"path_segments": [_segment()]}]},
        factor=1.2,
    )

    assert len(outcome.results) == 1
    assert outcome.results[0].similarity is None
    assert outcome.results[0].title == "日本語タイトル"
    assert any("置信阈值" in note for note in outcome.notes)


def test_soutubot_low_confidence_only_when_all_results_low() -> None:
    low = parse_soutubot_response({"results": [_hit(40.0, [_segment()])]}, factor=1.2)
    high = parse_soutubot_response({"results": [_hit(40.0, [_segment()])]}, factor=1.4)

    assert any("置信阈值" in note for note in low.notes)
    assert high.notes == []


def test_soutubot_surfaces_warnings_and_partial_results() -> None:
    outcome = parse_soutubot_response(
        {
            "status": "partial",
            "partial": True,
            "warnings": ["upstream slow"],
            "results": [_hit(60.0, [_segment()])],
        },
        factor=1.2,
    )

    assert outcome.notes[0] == "upstream slow"
    assert any("部分结果" in note for note in outcome.notes)


def test_soutubot_rejects_non_mapping_payload_and_reports_detail() -> None:
    for bad in (None, [], "text", 7):
        assert parse_soutubot_response(bad, factor=1.2).notes

    outcome = parse_soutubot_response(
        {"detail": "文件内容不是支持的图片格式"}, factor=1.2
    )
    assert outcome.results == []
    assert outcome.notes == ["文件内容不是支持的图片格式"]


def test_soutubot_url_fallbacks() -> None:
    outcome = parse_soutubot_response(
        {
            "results": [
                _hit(
                    80.0,
                    [
                        {
                            "source_key": "pixiv",
                            "metadata": {"pixiv_id": "102077634"},
                        }
                    ],
                )
            ]
        },
        factor=1.2,
    )

    result = outcome.results[0]
    assert result.url == "https://www.pixiv.net/artworks/102077634"
    assert result.title == ""
    assert result.author == ""
    assert result.thumbnail == ""


def test_soutubot_factor_and_source_normalization() -> None:
    assert normalize_factor(1.4) == "1.4"
    assert normalize_factor("1.4") == "1.4"
    assert normalize_factor(1.2) == "1.2"
    assert normalize_factor("bogus") == "1.2"
    assert confidence_threshold("1.4") == 35.0  # noqa: PLR2004 - site-side constant
    assert confidence_threshold("1.2") == 45.0  # noqa: PLR2004 - site-side constant
    assert source_display_name("unknown-site") == "unknown-site"
    assert source_display_name("") == "Soutubot"


def test_soutubot_client_posts_multipart_contract() -> None:
    post = AsyncMock(
        return_value=AsyncMock(json=lambda: {"results": [_hit(80.0, [_segment()])]})
    )
    client = _soutubot_client(post)

    outcome = asyncio.run(client.search(b"jpeg-bytes", "image/jpeg"))

    assert post.await_args is not None
    assert post.await_args.args == ("https://soutubot.moe/api/search",)
    kwargs = post.await_args.kwargs
    assert kwargs["data"] == {
        "factor": "1.2",
        "metadata_mode": "display",
        "top_k": "25",
    }
    filename, content, mime = kwargs["files"]["file"]
    assert filename == "image.jpg"
    assert content == b"jpeg-bytes"
    assert mime == "image/jpeg"
    assert len(outcome.results) == 1


def test_soutubot_client_reports_non_json_response() -> None:
    from src.plugins.utils import HttpRequestError

    def _raise() -> Any:
        raise ValueError("not json")

    client = _soutubot_client(AsyncMock(return_value=AsyncMock(json=_raise)))

    try:
        asyncio.run(client.search(b"x", "image/jpeg"))
    except HttpRequestError as e:
        assert "非 JSON" in e.message
    else:  # pragma: no cover - failure path
        raise AssertionError("expected HttpRequestError")


def test_imgsearch_combines_sources_and_notes() -> None:
    client = ImageSearchClient(_config())
    client._saucenao.search = AsyncMock(  # type: ignore[method-assign]
        return_value=SourceOutcome()
    )
    client._soutubot.search = AsyncMock(  # type: ignore[method-assign]
        return_value=parse_soutubot_response(
            {"results": [_hit(70.0, [_segment()])]}, factor=1.2
        )
    )

    results, errors, notes = asyncio.run(client.search(b"x", "image/jpeg"))

    assert [result.title for result in results] == ["日本語タイトル"]
    assert errors == []
    assert notes == []


def test_saucenao_applies_its_own_similarity_threshold() -> None:
    client = SauceNaoClient(_config(imgsearch_similarity_threshold=60.0))
    payload = {
        "header": {"status": 0},
        "results": [
            {
                "header": {"similarity": "91.5", "thumbnail": "https://t/1.jpg"},
                "data": {"title": "match", "ext_urls": ["https://example/1"]},
            },
            {
                "header": {"similarity": "40.0", "thumbnail": "https://t/2.jpg"},
                "data": {"title": "weak", "ext_urls": ["https://example/2"]},
            },
        ],
    }
    response = AsyncMock(json=lambda: payload)

    with patch("src.plugins.imgsearch.saucenao.http_post", return_value=response):
        outcome = asyncio.run(client.search(b"x", "image/jpeg"))

    assert [result.title for result in outcome.results] == ["match"]


def test_soutubot_results_are_not_filtered_by_the_saucenao_threshold() -> None:
    client = ImageSearchClient(_config())
    client._saucenao.search = AsyncMock(  # type: ignore[method-assign]
        return_value=SourceOutcome()
    )
    client._soutubot.search = AsyncMock(  # type: ignore[method-assign]
        return_value=parse_soutubot_response(
            {"results": [_hit(30.0, [_segment()])]}, factor=1.2, min_score=0
        )
    )

    results, _errors, _notes = asyncio.run(client.search(b"x", "image/jpeg"))

    assert len(results) == 1


def test_imgsearch_reports_source_failure_without_losing_other_results() -> None:
    from src.plugins.utils import HttpRequestError

    client = ImageSearchClient(_config())
    client._saucenao.search = AsyncMock(  # type: ignore[method-assign]
        side_effect=HttpRequestError("SauceNAO 返回数据异常")
    )
    client._soutubot.search = AsyncMock(  # type: ignore[method-assign]
        return_value=parse_soutubot_response(
            {"results": [_hit(70.0, [_segment()])]}, factor=1.2
        )
    )

    results, errors, _notes = asyncio.run(client.search(b"x", "image/jpeg"))

    assert len(results) == 1
    assert errors == ["SauceNAO: SauceNAO 返回数据异常"]


def test_imgsearch_fallback_keeps_results_warnings_and_source_errors() -> None:
    outcome = parse_soutubot_response(
        {"results": [_hit(70.0, [_segment()])], "warnings": ["partial response"]},
        factor=1.2,
    )
    image = io.BytesIO()
    Image.new("RGB", (1, 1)).save(image, format="PNG")
    with patch(
        "src.plugins.imgsearch.presentation.app_imgsearch_image_cq",
        side_effect=RuntimeError("browser unavailable"),
    ):
        reply = asyncio.run(
            render_results(
                image.getvalue(), outcome.results, ["SauceNAO: timeout"], outcome.notes
            )
        )

    assert isinstance(reply, str)
    assert "日本語タイトル" in reply
    assert "partial response" in reply
    assert "SauceNAO: timeout" in reply


def test_imgsearch_preview_is_resized_jpeg() -> None:
    source = io.BytesIO()
    Image.new("RGBA", (1600, 900), (20, 40, 60, 128)).save(source, format="PNG")

    preview = _preview_data_url(source.getvalue())

    assert preview.startswith("data:image/jpeg;base64,")
    encoded = preview.split(",", maxsplit=1)[1]
    with Image.open(io.BytesIO(base64.b64decode(encoded))) as image:
        assert image.format == "JPEG"
        assert image.mode == "RGB"
        assert image.size == (384, 216)
