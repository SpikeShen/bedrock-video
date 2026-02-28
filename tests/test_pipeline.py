"""
service.pipeline 单元测试

PipelineOrchestrator 的各阶段逻辑测试，所有外部依赖均 mock。
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

from bedrock_video.config import ServiceConfig
from bedrock_video.core.models import ContentType, EmbeddingMetadata, QueryResult, VideoSegment
from bedrock_video.job_store import JobStore
from bedrock_video.models import DownloadResult, UploadResult
from bedrock_video.pipeline import PipelineOrchestrator


@pytest.fixture
def pipeline_deps(service_config: ServiceConfig):
    """创建 PipelineOrchestrator 所需的全部 mock 依赖"""
    downloader = MagicMock()
    uploader = MagicMock()
    processor = MagicMock()
    embedding_generator = MagicMock()
    vector_backend = MagicMock()
    job_store = JobStore()
    result_writer = MagicMock()

    return {
        "config": service_config,
        "downloader": downloader,
        "uploader": uploader,
        "processor": processor,
        "embedding_generator": embedding_generator,
        "vector_backend": vector_backend,
        "job_store": job_store,
        "result_writer": result_writer,
    }


def _make_pipeline(deps: dict) -> PipelineOrchestrator:
    return PipelineOrchestrator(**deps)


class TestPipelineCheckMissionExists:
    """_check_mission_exists 测试"""

    @pytest.mark.asyncio
    async def test_returns_true_when_vectors_exist(
        self, pipeline_deps: dict
    ) -> None:
        pipeline = _make_pipeline(pipeline_deps)
        mock_backend = MagicMock()
        mock_backend.list_embeddings.return_value = [MagicMock()]

        result = await pipeline._check_mission_exists(mock_backend)
        assert result is True

    @pytest.mark.asyncio
    async def test_returns_false_when_no_vectors(
        self, pipeline_deps: dict
    ) -> None:
        pipeline = _make_pipeline(pipeline_deps)
        mock_backend = MagicMock()
        mock_backend.list_embeddings.return_value = []

        result = await pipeline._check_mission_exists(mock_backend)
        assert result is False

    @pytest.mark.asyncio
    async def test_returns_false_on_exception(
        self, pipeline_deps: dict
    ) -> None:
        pipeline = _make_pipeline(pipeline_deps)
        mock_backend = MagicMock()
        mock_backend.list_embeddings.side_effect = Exception("index not found")

        result = await pipeline._check_mission_exists(mock_backend)
        assert result is False


class TestPipelineDownloadVideos:
    """_download_videos 测试"""

    @pytest.mark.asyncio
    async def test_successful_downloads(self, pipeline_deps: dict) -> None:
        deps = pipeline_deps
        deps["downloader"].download_videos = AsyncMock(
            return_value=[
                DownloadResult(url="u1", local_path="/tmp/v1.mp4", success=True),
                DownloadResult(url="u2", local_path="/tmp/v2.mp4", success=True),
            ]
        )
        pipeline = _make_pipeline(deps)

        job_id = await deps["job_store"].create_job("m1", ["u1", "u2"], "p")
        paths = await pipeline._download_videos(job_id, ["u1", "u2"])

        assert len(paths) == 2

    @pytest.mark.asyncio
    async def test_partial_failure_marks_url(self, pipeline_deps: dict) -> None:
        deps = pipeline_deps
        deps["downloader"].download_videos = AsyncMock(
            return_value=[
                DownloadResult(url="u1", local_path="/tmp/v1.mp4", success=True),
                DownloadResult(url="u2", success=False, error="timeout"),
            ]
        )
        pipeline = _make_pipeline(deps)

        job_id = await deps["job_store"].create_job("m1", ["u1", "u2"], "p")
        paths = await pipeline._download_videos(job_id, ["u1", "u2"])

        assert len(paths) == 1
        job = await deps["job_store"].get_job(job_id)
        assert len(job["failed_urls"]) == 1
        assert job["failed_urls"][0]["url"] == "u2"


class TestPipelineUploadVideos:
    """_upload_videos 测试"""

    @pytest.mark.asyncio
    async def test_successful_uploads(self, pipeline_deps: dict) -> None:
        deps = pipeline_deps
        deps["uploader"].upload_videos = AsyncMock(
            return_value=[
                UploadResult(
                    local_path="/tmp/v1.mp4",
                    s3_uri="s3://b/videos/m1/v1.mp4",
                    success=True,
                ),
            ]
        )
        pipeline = _make_pipeline(deps)

        uploaded = await pipeline._upload_videos(["/tmp/v1.mp4"], "m1")
        assert len(uploaded) == 1
        assert uploaded[0]["s3_uri"] == "s3://b/videos/m1/v1.mp4"


class TestPipelineSegmentVideos:
    """_segment_videos 测试"""

    @pytest.mark.asyncio
    async def test_segments_with_s3_uri(self, pipeline_deps: dict) -> None:
        deps = pipeline_deps
        seg = VideoSegment(
            segment_id="seg_0",
            video_path="/tmp/v.mp4",
            start_time=0.0,
            end_time=15.0,
            segment_index=0,
        )
        deps["processor"].segment_video.return_value = [seg]
        pipeline = _make_pipeline(deps)

        uploaded = [{"local_path": "/tmp/v.mp4", "s3_uri": "s3://b/v.mp4"}]
        segments = await pipeline._segment_videos(uploaded)

        assert len(segments) == 1
        assert segments[0].s3_uri == "s3://b/v.mp4"

    @pytest.mark.asyncio
    async def test_segment_failure_continues(self, pipeline_deps: dict) -> None:
        """单个视频分段失败不影响其他视频"""
        deps = pipeline_deps
        seg = VideoSegment(
            segment_id="seg_0",
            video_path="/tmp/v2.mp4",
            start_time=0.0,
            end_time=15.0,
            segment_index=0,
        )
        deps["processor"].segment_video.side_effect = [
            Exception("corrupt file"),
            [seg],
        ]
        pipeline = _make_pipeline(deps)

        uploaded = [
            {"local_path": "/tmp/v1.mp4", "s3_uri": "s3://b/v1.mp4"},
            {"local_path": "/tmp/v2.mp4", "s3_uri": "s3://b/v2.mp4"},
        ]
        segments = await pipeline._segment_videos(uploaded)

        assert len(segments) == 1
        assert segments[0].segment_id == "seg_0"


class TestPipelineRetrieve:
    """_retrieve 测试"""

    @pytest.mark.asyncio
    async def test_retrieve_returns_results(self, pipeline_deps: dict) -> None:
        deps = pipeline_deps
        mock_backend = MagicMock()
        qr = QueryResult(
            embedding_id="e1",
            similarity_score=0.9,
            metadata=EmbeddingMetadata(
                content_type=ContentType.VIDEO,
                source_path="s3://b/v.mp4",
                timestamp=1.0,
                embedding_id="e1",
            ),
        )
        mock_backend.query.return_value = [qr]

        # Mock embedding generator to return a numpy array
        deps["embedding_generator"].generate_text_embedding.return_value = (
            np.zeros(1024, dtype=np.float32)
        )
        pipeline = _make_pipeline(deps)

        results = await pipeline._retrieve("find drone", mock_backend)
        assert len(results) == 1
        assert results[0].similarity_score == 0.9


class TestPipelineRunFullFlow:
    """run() 完整流程测试"""

    @pytest.mark.asyncio
    async def test_run_completes_successfully(self, pipeline_deps: dict) -> None:
        """完整流水线执行成功"""
        deps = pipeline_deps
        job_store = deps["job_store"]
        job_id = await job_store.create_job(
            "m1", ["https://example.com/v.mp4"], "find drone"
        )

        # Mock _check_mission_exists -> False (need full pipeline)
        seg = VideoSegment(
            segment_id="seg_0",
            video_path="/tmp/v.mp4",
            start_time=0.0,
            end_time=15.0,
            segment_index=0,
        )
        deps["downloader"].download_videos = AsyncMock(
            return_value=[
                DownloadResult(
                    url="https://example.com/v.mp4",
                    local_path="/tmp/v.mp4",
                    success=True,
                ),
            ]
        )
        deps["uploader"].upload_videos = AsyncMock(
            return_value=[
                UploadResult(
                    local_path="/tmp/v.mp4",
                    s3_uri="s3://b/videos/m1/v.mp4",
                    success=True,
                ),
            ]
        )
        deps["processor"].segment_video.return_value = [seg]
        deps["embedding_generator"].generate_video_embedding.return_value = (
            np.ones(1024, dtype=np.float32)
        )
        deps["embedding_generator"].generate_text_embedding.return_value = (
            np.ones(1024, dtype=np.float32)
        )

        # Mock vector backend
        mock_backend = MagicMock()
        mock_backend.list_embeddings.return_value = []
        mock_backend.store_batch.return_value = ["e1"]
        mock_backend.query.return_value = []

        deps["result_writer"].write_results = AsyncMock(return_value="s3://b/results/r.json")

        pipeline = _make_pipeline(deps)

        # Patch _create_mission_backend to return our mock
        pipeline._create_mission_backend = MagicMock(return_value=mock_backend)

        await pipeline.run(job_id)

        job = await job_store.get_job(job_id)
        assert job["status"] == "completed"

    @pytest.mark.asyncio
    async def test_run_marks_failed_on_error(self, pipeline_deps: dict) -> None:
        """流水线异常时标记任务为 failed"""
        deps = pipeline_deps
        job_store = deps["job_store"]
        job_id = await job_store.create_job("m1", ["u1"], "p")

        # Make download raise
        deps["downloader"].download_videos = AsyncMock(
            return_value=[]
        )

        pipeline = _make_pipeline(deps)
        mock_backend = MagicMock()
        mock_backend.list_embeddings.return_value = []
        pipeline._create_mission_backend = MagicMock(return_value=mock_backend)

        await pipeline.run(job_id)

        job = await job_store.get_job(job_id)
        assert job["status"] == "failed"
        assert "No videos downloaded" in job["error_message"]
