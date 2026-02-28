"""
service.video_uploader 单元测试
"""

import tempfile
import os
from unittest.mock import MagicMock

import pytest

from bedrock_video.video_uploader import VideoUploader


class TestVideoUploaderUpload:
    """upload_videos 测试"""

    @pytest.mark.asyncio
    async def test_successful_upload(self, mock_s3_client: MagicMock) -> None:
        """成功上传返回 s3_uri"""
        uploader = VideoUploader(mock_s3_client, "test-bucket")

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
            f.write(b"fake video")
            tmp_path = f.name

        try:
            results = await uploader.upload_videos([tmp_path], "mission-001")
        finally:
            os.unlink(tmp_path)

        assert len(results) == 1
        assert results[0].success is True
        assert "s3://test-bucket/videos/mission-001/" in results[0].s3_uri
        mock_s3_client.upload_file.assert_called_once()

    @pytest.mark.asyncio
    async def test_upload_failure(self, mock_s3_client: MagicMock) -> None:
        """S3 上传失败返回 error"""
        mock_s3_client.upload_file.side_effect = Exception("access denied")
        uploader = VideoUploader(mock_s3_client, "test-bucket")

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
            f.write(b"fake video")
            tmp_path = f.name

        try:
            results = await uploader.upload_videos([tmp_path], "mission-001")
        finally:
            os.unlink(tmp_path)

        assert len(results) == 1
        assert results[0].success is False
        assert "access denied" in results[0].error

    @pytest.mark.asyncio
    async def test_upload_multiple_files(self, mock_s3_client: MagicMock) -> None:
        """多文件上传"""
        uploader = VideoUploader(mock_s3_client, "test-bucket")
        paths = []

        for i in range(3):
            with tempfile.NamedTemporaryFile(
                suffix=f"_{i}.mp4", delete=False
            ) as f:
                f.write(b"data")
                paths.append(f.name)

        try:
            results = await uploader.upload_videos(paths, "m1")
        finally:
            for p in paths:
                os.unlink(p)

        assert len(results) == 3
        assert all(r.success for r in results)
