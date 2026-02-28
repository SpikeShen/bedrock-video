"""
后台任务处理 Worker

提供 process_job 异步函数和工厂函数 create_process_job_fn，
用于将 PipelineOrchestrator 与 FastAPI BackgroundTasks 集成。
Worker 逐个处理任务（顺序执行），每次处理一个 Job。
"""

import logging
from typing import Callable, Coroutine, Any

from .job_store import JobStore
from .pipeline import PipelineOrchestrator

logger = logging.getLogger(__name__)


def create_process_job_fn(
    pipeline: PipelineOrchestrator,
) -> Callable[..., Coroutine[Any, Any, None]]:
    """创建后台任务处理函数

    返回一个闭包，捕获 PipelineOrchestrator 引用，
    签名匹配 routes.py 中 BackgroundTasks 的调用约定：
    (job_id: str, job_store: JobStore) -> None

    Args:
        pipeline: 流水线编排器实例

    Returns:
        异步处理函数，可直接传给 set_process_job_fn()
    """

    async def process_job(job_id: str, job_store: JobStore) -> None:
        """处理单个视频分析任务

        更新任务状态为 processing，然后委托给 PipelineOrchestrator 执行。
        Pipeline.run() 内部已处理所有阶段状态更新和异常捕获。

        Args:
            job_id: 任务唯一标识符
            job_store: 任务状态存储实例
        """
        logger.info("Worker picked up job: job_id=%s", job_id)

        # Set status to "processing" when worker picks up the job
        await job_store.update_status(job_id, "processing")

        # Delegate to pipeline — it handles stage updates and error handling
        await pipeline.run(job_id)

        logger.info("Worker finished job: job_id=%s", job_id)

    return process_job
