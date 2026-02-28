"""
service.result_writer 单元测试
"""

import json
from dataclasses import dataclass
from unittest.mock import MagicMock

import pytest

from bedrock_video.result_writer import ResultWriter


@dataclass
class FakeMetadata:
    """模拟 QueryResult.metadata"""
    source_path: str = "s3://bucket/video.mp4"
    segment_index: int = 0
    segment_start: float = 0.0
    segment_end: float = 15.0


@dataclass
class FakeQueryResult:
    """模拟 QueryResult"""
    similarity_score: float = 0.95
    metadata: FakeMetadata = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = FakeMetadata()


class TestResultWriterWrite:
    """write_results 测试"""

    @pytest.mark.asyncio
    async def test_write_results_calls_put_object(
        self, mock_s3_client: MagicMock
    ) -> None:
        """写入结果调用 S3 put_object"""
        writer = ResultWriter(mock_s3_client, "test-bucket")

        search_results = [
            FakeQueryResult(similarity_score=0.95),
            FakeQueryResult(similarity_score=0.80),
        ]

        s3_uri = await writer.write_results(
            job_id="job-1",
            mission_id="m-1",
            prompt="find drone",
            search_results=search_results,
        )

        assert s3_uri == "s3://test-bucket/results/job-1/result.json"
        mock_s3_client.put_object.assert_called_once()

        # Verify the JSON payload
        call_kwargs = mock_s3_client.put_object.call_args[1]
        assert call_kwargs["Bucket"] == "test-bucket"
        assert call_kwargs["Key"] == "results/job-1/result.json"

        body = json.loads(call_kwargs["Body"].decode("utf-8"))
        assert body["job_id"] == "job-1"
        assert body["missionId"] == "m-1"
        assert body["total_results"] == 2
        assert len(body["results"]) == 2

    @pytest.mark.asyncio
    async def test_write_empty_results(self, mock_s3_client: MagicMock) -> None:
        """空结果列表也能正常写入"""
        writer = ResultWriter(mock_s3_client, "test-bucket")

        s3_uri = await writer.write_results(
            job_id="job-2",
            mission_id="m-2",
            prompt="nothing",
            search_results=[],
        )

        assert "job-2" in s3_uri
        call_kwargs = mock_s3_client.put_object.call_args[1]
        body = json.loads(call_kwargs["Body"].decode("utf-8"))
        assert body["total_results"] == 0
