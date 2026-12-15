import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import curl_cffi
import httpx
import pytest
from bilibili_api.video import Video

from src.plugins.media_parser import download
from src.plugins.media_parser.config import pconfig
from src.plugins.media_parser.exception import IgnoreException
from src.plugins.media_parser.matchers import _download_bm
from src.plugins.media_parser.parsers.bilibili import BilibiliParser
from src.plugins.media_parser.queue import ParseTaskQueue

_EDGE = "https://node.edge.mountaintoys.cn:4483/stream?x=1&sign=A%2FB"
_FIRST = "https://one.bilivideo.com/stream?sign=1%2B2&x=2"
_SECOND = "https://two.bilivideo.com/stream?sign=3%3D&x=4"


def _track(
    url: str, backups: list[str] | None, *, audio: bool = False
) -> dict[str, Any]:
    return {
        "id": 30280 if audio else 80,
        "base_url": url,
        "backup_url": backups,
        "codecs": "mp4a.40.2" if audio else "avc1.640033",
        "bandwidth": 1024,
        "frame_rate": "30",
        "width": 1920,
        "height": 1080,
        "sar": "1:1",
        "mime_type": "audio/mp4" if audio else "video/mp4",
        "segment_base": {"initialization": "0-9", "index_range": "10-99"},
    }


def test_selected_dash_tracks_keep_only_their_own_signed_mirrors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_codec = _track("https://av1.example/video", ["https://av1.bilivideo.com/v"])
    other_codec["codecs"] = "av01.0.08M.08.0.110.01.01.01.0"
    lookalike = "https://notbilivideo.com/path?host=a.bilivideo.com"
    dash = {
        "video": [other_codec, _track(_EDGE, [lookalike, _FIRST, _FIRST, _SECOND])],
        "audio": [_track(_FIRST, [_EDGE, _SECOND, _FIRST], audio=True)],
    }
    monkeypatch.setattr(
        Video, "get_download_url", AsyncMock(return_value={"dash": dash})
    )
    video = Video(bvid="BV1yokhzXEdz")
    selected = asyncio.run(BilibiliParser().extract_download_urls(video=video))
    assert selected == ((_FIRST, _SECOND, _EDGE, lookalike), (_FIRST, _SECOND, _EDGE))


def test_video_only_without_mirrors_keeps_primary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dash = {"video": [_track(_EDGE, None)], "audio": None}
    monkeypatch.setattr(
        Video, "get_download_url", AsyncMock(return_value={"dash": dash})
    )
    video = Video(bvid="BV1yokhzXEdz")
    assert asyncio.run(BilibiliParser().extract_download_urls(video=video)) == (
        (_EDGE,),
        None,
    )


def test_failed_audio_switches_cdn_without_redownloading_video(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = "https://one.bilivideo.com/video"
    requested: list[str] = []

    def serve(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url == video:
            return httpx.Response(200, content=b"video")
        if url == _FIRST:
            return httpx.Response(
                200, headers={"content-length": "90"}, content=b"truncated audio"
            )
        if url == _SECOND:
            return httpx.Response(200, content=b"audio")
        raise AssertionError(url)

    async def merge(
        *, v_path: Path, a_path: Path, output_path: Path, output_format: str
    ) -> None:
        assert output_format == "mp4"
        video_data, audio_data = await asyncio.gather(
            asyncio.to_thread(v_path.read_bytes), asyncio.to_thread(a_path.read_bytes)
        )
        await asyncio.to_thread(output_path.write_bytes, video_data + audio_data)

    monkeypatch.setattr(download, "merge_av", merge)
    monkeypatch.setattr(download.downloader, "cache_dir", tmp_path)

    async def run() -> Path:
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            monkeypatch.setattr(download.downloader, "client", client)
            return await download.downloader.download_av_and_merge(
                (video,), (_FIRST, _SECOND, _EDGE), output_path=tmp_path / "out.mp4"
            )

    result = asyncio.run(run())
    assert result.read_bytes() == b"videoaudio"
    assert list(tmp_path.iterdir()) == [result]
    assert requested.count(video) == 1
    assert [u for u in requested if u != video] == [_FIRST, _SECOND]


def test_bm_reaches_original_edge_before_retrying_with_fresh_urls(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[str] = []
    fresh = "https://one.bilivideo.com/stream?sign=fresh"

    def serve(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        events.append(url)
        if url == fresh:
            return httpx.Response(200, content=b"fresh audio")
        if url == _FIRST:
            return httpx.Response(403)
        raise httpx.ConnectTimeout("offline")

    parser = BilibiliParser()
    monkeypatch.setattr(parser.downloader, "cache_dir", tmp_path)
    monkeypatch.setattr(pconfig, "parser_bili_ck", None)
    monkeypatch.setattr(
        parser.downloader,
        "_download_file_with_curl_cffi",
        AsyncMock(side_effect=curl_cffi.CurlError("timeout")),
    )
    responses = [
        {
            "dash": {
                "video": [_track(_EDGE, None)],
                "audio": [_track(_EDGE, urls, audio=True)],
            }
        }
        for urls in ([_FIRST, _SECOND], [fresh])
    ]
    monkeypatch.setattr(Video, "get_download_url", AsyncMock(side_effect=responses))

    async def attempt() -> Path:
        events.append("extract")
        return await _download_bm(parser, "BV1yokhzXEdz", 0)

    async def run() -> Path:
        queue = ParseTaskQueue(concurrency=1, max_retries=1, retry_delay=0)
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            monkeypatch.setattr(parser.downloader, "client", client)
            try:
                return await queue.submit(attempt)
            finally:
                await queue.shutdown()

    assert asyncio.run(run()).read_bytes() == b"fresh audio"
    assert events == ["extract", _FIRST, _SECOND, _EDGE, "extract", fresh]
    assert not list(tmp_path.glob("*.part"))


def test_size_limit_does_not_trigger_mirror_download(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def serve(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == _FIRST
        return httpx.Response(200, headers={"content-length": str(2 * 1024 * 1024)})

    monkeypatch.setattr(pconfig, "parser_max_size", 1)
    monkeypatch.setattr(download.downloader, "cache_dir", tmp_path)

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            monkeypatch.setattr(download.downloader, "client", client)
            await download.downloader.download_video((_FIRST, _EDGE))

    with pytest.raises(IgnoreException):
        asyncio.run(run())
    assert not list(tmp_path.iterdir())
