"""
service.routes 单元测试

使用 httpx.AsyncClient + FastAPI TestClient 测试 API 端点。
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bedrock_video.job_store import JobStore
from bedrock_video.routes import router, set_process_job_fn


def _create_test_app() -> FastAPI:
    """创建测试用 FastAPI 应用"""
    app = FastAPI()
    app.include_router(router)
    app.state.job_store = JobStore()
    app.state.s3_client = MagicMock()
    app.state.s3_bucket = "test-bucket"
    return app


class TestSubmitTask:
    """POST /api/v1/analyze 测试"""

    def setup_method(self) -> None:
        self.app = _create_test_app()
        # Replace process_job_fn with a no-op async function
        set_process_job_fn(AsyncMock())
        self.client = TestClient(self.app)

    def test_valid_submit(self) -> None:
        """合法请求返回 200 和 job_id"""
        resp = self.client.post(
            "/api/v1/analyze",
            json={
                "missionId": "m1",
                "videoList": ["https://example.com/v.mp4"],
                "prompt": "find drone",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "job_id" in data
        assert len(data["job_id"]) == 36  # UUID

    def test_empty_mission_id_returns_400(self) -> None:
        """空 missionId 返回 400"""
        resp = self.client.post(
            "/api/v1/analyze",
            json={
                "missionId": "",
                "videoList": ["https://example.com/v.mp4"],
                "prompt": "find drone",
            },
        )
        assert resp.status_code == 400

    def test_empty_video_list_returns_400(self) -> None:
        """空 videoList 返回 400"""
        resp = self.client.post(
            "/api/v1/analyze",
            json={
                "missionId": "m1",
                "videoList": [],
                "prompt": "find drone",
            },
        )
        assert resp.status_code == 400

    def test_empty_prompt_returns_400(self) -> None:
        """空 prompt 返回 400"""
        resp = self.client.post(
            "/api/v1/analyze",
            json={
                "missionId": "m1",
                "videoList": ["https://example.com/v.mp4"],
                "prompt": "",
            },
        )
        assert resp.status_code == 400

    def test_invalid_json_returns_400(self) -> None:
        """非法 JSON 返回 400"""
        resp = self.client.post(
            "/api/v1/analyze",
            content=b"not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 400


class TestQueryJobStatus:
    """GET /api/v1/jobs/{job_id} 测试"""

    def setup_method(self) -> None:
        self.app = _create_test_app()
        set_process_job_fn(AsyncMock())
        self.client = TestClient(self.app)

    def test_nonexistent_job_returns_404(self) -> None:
        """不存在的 job_id 返回 404"""
        resp = self.client.get("/api/v1/jobs/nonexistent-id")
        assert resp.status_code == 404

    def test_pending_job_status(self) -> None:
        """新创建的任务状态为 pending"""
        # Submit a task first
        submit_resp = self.client.post(
            "/api/v1/analyze",
            json={
                "missionId": "m1",
                "videoList": ["https://example.com/v.mp4"],
                "prompt": "test",
            },
        )
        job_id = submit_resp.json()["job_id"]

        # Query status
        resp = self.client.get(f"/api/v1/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["job_id"] == job_id
        assert data["status"] == "pending"

    def test_failed_job_shows_error(self) -> None:
        """失败任务返回错误信息"""
        # Create job directly in store
        import asyncio

        job_store: JobStore = self.app.state.job_store
        job_id = asyncio.get_event_loop().run_until_complete(
            job_store.create_job("m1", ["u1"], "p1")
        )
        asyncio.get_event_loop().run_until_complete(
            job_store.update_status(job_id, "failed", error="out of memory")
        )

        resp = self.client.get(f"/api/v1/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "failed"
        assert "out of memory" in data["message"]
