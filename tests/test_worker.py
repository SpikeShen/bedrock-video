"""
service.worker 单元测试
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from bedrock_video.job_store import JobStore
from bedrock_video.worker import create_process_job_fn


class TestCreateProcessJobFn:
    """create_process_job_fn 工厂函数测试"""

    @pytest.mark.asyncio
    async def test_returns_callable(self) -> None:
        """返回可调用的异步函数"""
        pipeline = MagicMock()
        pipeline.run = AsyncMock()
        fn = create_process_job_fn(pipeline)
        assert callable(fn)

    @pytest.mark.asyncio
    async def test_calls_pipeline_run(self) -> None:
        """调用 pipeline.run 并传入 job_id"""
        pipeline = MagicMock()
        pipeline.run = AsyncMock()
        fn = create_process_job_fn(pipeline)

        job_store = JobStore()
        job_id = await job_store.create_job("m1", ["u1"], "p1")

        await fn(job_id, job_store)

        pipeline.run.assert_awaited_once_with(job_id)

    @pytest.mark.asyncio
    async def test_updates_status_to_processing(self) -> None:
        """执行前将状态更新为 processing"""
        pipeline = MagicMock()
        pipeline.run = AsyncMock()
        fn = create_process_job_fn(pipeline)

        job_store = JobStore()
        job_id = await job_store.create_job("m1", ["u1"], "p1")

        await fn(job_id, job_store)

        job = await job_store.get_job(job_id)
        # Status should be "processing" (pipeline.run is mocked, won't change it)
        assert job["status"] == "processing"
