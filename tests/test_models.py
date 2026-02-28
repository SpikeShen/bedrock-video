"""
service.models 单元测试（Pydantic API 模型 + dataclass 内部模型）
"""

import pytest
from pydantic import ValidationError

from bedrock_video.models import (
    DownloadResult,
    JobStatusResponse,
    TaskSubmitRequest,
    TaskSubmitResponse,
    UploadResult,
)


class TestTaskSubmitRequest:
    """TaskSubmitRequest 验证测试"""

    def test_valid_request(self) -> None:
        req = TaskSubmitRequest(
            missionId="m1",
            videoList=["https://example.com/v.mp4"],
            prompt="find drone",
        )
        assert req.missionId == "m1"
        assert len(req.videoList) == 1

    def test_empty_mission_id_raises(self) -> None:
        with pytest.raises(ValidationError):
            TaskSubmitRequest(
                missionId="",
                videoList=["https://example.com/v.mp4"],
                prompt="find drone",
            )

    def test_whitespace_mission_id_raises(self) -> None:
        with pytest.raises(ValidationError):
            TaskSubmitRequest(
                missionId="   ",
                videoList=["https://example.com/v.mp4"],
                prompt="find drone",
            )

    def test_empty_video_list_raises(self) -> None:
        with pytest.raises(ValidationError):
            TaskSubmitRequest(
                missionId="m1",
                videoList=[],
                prompt="find drone",
            )

    def test_empty_prompt_raises(self) -> None:
        with pytest.raises(ValidationError):
            TaskSubmitRequest(
                missionId="m1",
                videoList=["https://example.com/v.mp4"],
                prompt="",
            )


class TestTaskSubmitResponse:
    """TaskSubmitResponse 测试"""

    def test_serialization(self) -> None:
        resp = TaskSubmitResponse(job_id="abc-123")
        assert resp.job_id == "abc-123"
        assert resp.model_dump() == {"job_id": "abc-123"}


class TestJobStatusResponse:
    """JobStatusResponse 测试"""

    def test_minimal(self) -> None:
        resp = JobStatusResponse(job_id="j1", status="pending")
        assert resp.message is None
        assert resp.result is None

    def test_with_result(self) -> None:
        resp = JobStatusResponse(
            job_id="j1",
            status="completed",
            message="done",
            result={"key": "value"},
        )
        assert resp.result == {"key": "value"}


class TestDownloadResult:
    """DownloadResult dataclass 测试"""

    def test_success(self) -> None:
        r = DownloadResult(url="http://a.com/v.mp4", local_path="/tmp/v.mp4", success=True)
        assert r.success is True
        assert r.error is None

    def test_failure(self) -> None:
        r = DownloadResult(url="http://a.com/v.mp4", success=False, error="timeout")
        assert r.local_path is None
        assert r.error == "timeout"


class TestUploadResult:
    """UploadResult dataclass 测试"""

    def test_success(self) -> None:
        r = UploadResult(local_path="/tmp/v.mp4", s3_uri="s3://b/k", success=True)
        assert r.success is True

    def test_failure(self) -> None:
        r = UploadResult(local_path="/tmp/v.mp4", success=False, error="access denied")
        assert r.s3_uri is None
