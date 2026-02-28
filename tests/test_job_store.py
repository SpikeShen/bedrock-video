"""
service.job_store 单元测试
"""

import pytest

from bedrock_video.exceptions import JobNotFoundError
from bedrock_video.job_store import JobStore


@pytest.fixture
def store() -> JobStore:
    return JobStore()


class TestJobStoreCreateJob:
    """create_job 测试"""

    @pytest.mark.asyncio
    async def test_create_returns_uuid(self, store: JobStore) -> None:
        job_id = await store.create_job("m1", ["url1"], "prompt")
        assert isinstance(job_id, str)
        assert len(job_id) == 36  # UUID format

    @pytest.mark.asyncio
    async def test_create_sets_pending_status(self, store: JobStore) -> None:
        job_id = await store.create_job("m1", ["url1"], "prompt")
        job = await store.get_job(job_id)
        assert job["status"] == "pending"
        assert job["missionId"] == "m1"
        assert job["video_list"] == ["url1"]
        assert job["prompt"] == "prompt"

    @pytest.mark.asyncio
    async def test_create_multiple_jobs(self, store: JobStore) -> None:
        id1 = await store.create_job("m1", ["u1"], "p1")
        id2 = await store.create_job("m2", ["u2"], "p2")
        assert id1 != id2


class TestJobStoreGetJob:
    """get_job 测试"""

    @pytest.mark.asyncio
    async def test_get_nonexistent_raises(self, store: JobStore) -> None:
        with pytest.raises(JobNotFoundError):
            await store.get_job("nonexistent-id")

    @pytest.mark.asyncio
    async def test_get_returns_copy(self, store: JobStore) -> None:
        """返回的是副本，修改不影响内部状态"""
        job_id = await store.create_job("m1", ["u1"], "p1")
        job = await store.get_job(job_id)
        job["status"] = "hacked"
        original = await store.get_job(job_id)
        assert original["status"] == "pending"


class TestJobStoreUpdateStatus:
    """update_status 测试"""

    @pytest.mark.asyncio
    async def test_update_status(self, store: JobStore) -> None:
        job_id = await store.create_job("m1", ["u1"], "p1")
        await store.update_status(job_id, "processing", stage="downloading")
        job = await store.get_job(job_id)
        assert job["status"] == "processing"
        assert job["processing_stage"] == "downloading"

    @pytest.mark.asyncio
    async def test_update_with_error(self, store: JobStore) -> None:
        job_id = await store.create_job("m1", ["u1"], "p1")
        await store.update_status(job_id, "failed", error="boom")
        job = await store.get_job(job_id)
        assert job["status"] == "failed"
        assert job["error_message"] == "boom"

    @pytest.mark.asyncio
    async def test_update_nonexistent_raises(self, store: JobStore) -> None:
        with pytest.raises(JobNotFoundError):
            await store.update_status("bad-id", "processing")


class TestJobStoreMarkUrlFailed:
    """mark_url_failed 测试"""

    @pytest.mark.asyncio
    async def test_mark_url_failed(self, store: JobStore) -> None:
        job_id = await store.create_job("m1", ["u1", "u2"], "p1")
        await store.mark_url_failed(job_id, "u1", "404 not found")
        job = await store.get_job(job_id)
        assert len(job["failed_urls"]) == 1
        assert job["failed_urls"][0]["url"] == "u1"
        assert job["failed_urls"][0]["error"] == "404 not found"

    @pytest.mark.asyncio
    async def test_mark_url_failed_nonexistent_raises(self, store: JobStore) -> None:
        with pytest.raises(JobNotFoundError):
            await store.mark_url_failed("bad-id", "u1", "err")
