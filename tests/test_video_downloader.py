"""
service.video_downloader 单元测试
"""

import os
import tempfile
from unittest.mock import AsyncMock, patch, MagicMock

import httpx
import pytest

from bedrock_video.video_downloader import VideoDownloader


class TestVideoDownloaderExtractFilename:
    """_extract_filename 静态方法测试"""

    def test_normal_url(self) -> None:
        name = VideoDownloader._extract_filename("https://oss.example.com/videos/test.mp4")
        assert name == "test.mp4"

    def test_url_with_query_params(self) -> None:
        name = VideoDownloader._extract_filename(
            "https://oss.example.com/videos/test.mp4?token=abc"
        )
        assert name == "test.mp4"

    def test_url_encoded_filename(self) -> None:
        name = VideoDownloader._extract_filename(
            "https://oss.example.com/videos/%E6%B5%8B%E8%AF%95.mp4"
        )
        assert name == "测试.mp4"

    def test_empty_path_uses_hash(self) -> None:
        name = VideoDownloader._extract_filename("https://example.com/")
        assert name.startswith("video_")
        assert name.endswith(".mp4")


class TestVideoDownloaderDownload:
    """download_videos 测试"""

    @pytest.mark.asyncio
    async def test_successful_download(self) -> None:
        """成功下载返回 success=True 和 local_path"""
        downloader = VideoDownloader(max_retries=1, base_delay=0.0)

        mock_response = MagicMock()
        mock_response.content = b"fake video data"
        mock_response.raise_for_status = MagicMock()

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("httpx.AsyncClient") as MockClient:
                mock_client = AsyncMock()
                mock_client.get = AsyncMock(return_value=mock_response)
                mock_client.__aenter__ = AsyncMock(return_value=mock_client)
                mock_client.__aexit__ = AsyncMock(return_value=False)
                MockClient.return_value = mock_client

                results = await downloader.download_videos(
                    ["https://example.com/video.mp4"], tmpdir
                )

        assert len(results) == 1
        assert results[0].success is True
        assert results[0].url == "https://example.com/video.mp4"

    @pytest.mark.asyncio
    async def test_failed_download_after_retries(self) -> None:
        """所有重试失败后返回 success=False"""
        downloader = VideoDownloader(max_retries=2, base_delay=0.0)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("httpx.AsyncClient") as MockClient:
                mock_client = AsyncMock()
                mock_client.get = AsyncMock(
                    side_effect=httpx.ConnectError("refused")
                )
                mock_client.__aenter__ = AsyncMock(return_value=mock_client)
                mock_client.__aexit__ = AsyncMock(return_value=False)
                MockClient.return_value = mock_client

                results = await downloader.download_videos(
                    ["https://example.com/video.mp4"], tmpdir
                )

        assert len(results) == 1
        assert results[0].success is False
        assert "Network error" in results[0].error
