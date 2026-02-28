"""
任务状态存储

基于内存字典的任务状态管理，使用 asyncio.Lock 保证线程安全。
支持任务创建、状态更新、失败 URL 记录等操作。
"""

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from .exceptions import JobNotFoundError

logger = logging.getLogger(__name__)

# Valid status values
VALID_STATUSES = {
    "pending",
    "processing",
    "downloading",
    "uploading",
    "segmenting",
    "vectorizing",
    "retrieving",
    "analyzing",
    "writing_results",
    "completed",
    "failed",
}


class JobStore:
    """任务状态存储

    基于内存字典的任务元数据存储，使用 asyncio.Lock 保证并发安全。

    Attributes:
        _jobs: 任务元数据字典，key 为 job_id
        _lock: asyncio 锁，保证并发操作安全
    """

    def __init__(self) -> None:
        """初始化 JobStore。"""
        self._jobs: Dict[str, dict] = {}
        self._lock = asyncio.Lock()
        logger.info("JobStore initialized (in-memory backend)")

    async def create_job(
        self, mission_id: str, video_list: List[str], prompt: str
    ) -> str:
        """创建新任务

        生成唯一 job_id，初始化任务元数据，状态设为 pending。

        Args:
            mission_id: 任务标识符，用于去重判断
            video_list: 视频 URL 列表
            prompt: 查询提示词

        Returns:
            str: 生成的唯一 job_id (UUID)
        """
        job_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()

        job_metadata = {
            "job_id": job_id,
            "missionId": mission_id,
            "video_list": video_list,
            "prompt": prompt,
            "status": "pending",
            "processing_stage": None,
            "error_message": None,
            "created_at": now,
            "updated_at": now,
            "failed_urls": [],
        }

        async with self._lock:
            self._jobs[job_id] = job_metadata

        logger.info(
            "Job created: job_id=%s, missionId=%s, videos=%d",
            job_id,
            mission_id,
            len(video_list),
        )
        return job_id

    async def get_job(self, job_id: str) -> dict:
        """获取任务元数据

        Args:
            job_id: 任务唯一标识符

        Returns:
            dict: 任务元数据的副本

        Raises:
            JobNotFoundError: 当 job_id 不存在时抛出
        """
        async with self._lock:
            if job_id not in self._jobs:
                raise JobNotFoundError(f"Job not found: {job_id}")
            # Return a copy to prevent external mutation
            return dict(self._jobs[job_id])

    async def update_status(
        self,
        job_id: str,
        status: str,
        stage: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        """更新任务状态

        更新任务的 status、processing_stage、error_message 和 updated_at。

        Args:
            job_id: 任务唯一标识符
            status: 新状态值
            stage: 处理阶段（可选）
            error: 错误信息（可选）

        Raises:
            JobNotFoundError: 当 job_id 不存在时抛出
        """
        async with self._lock:
            if job_id not in self._jobs:
                raise JobNotFoundError(f"Job not found: {job_id}")

            job = self._jobs[job_id]
            job["status"] = status
            job["updated_at"] = datetime.now(timezone.utc).isoformat()

            if stage is not None:
                job["processing_stage"] = stage
            if error is not None:
                job["error_message"] = error

        logger.info(
            "Job status updated: job_id=%s, status=%s, stage=%s",
            job_id,
            status,
            stage,
        )

    async def mark_url_failed(
        self, job_id: str, url: str, error: str
    ) -> None:
        """标记 URL 下载失败

        将失败的 URL 及错误信息追加到任务的 failed_urls 列表。

        Args:
            job_id: 任务唯一标识符
            url: 失败的视频 URL
            error: 错误信息

        Raises:
            JobNotFoundError: 当 job_id 不存在时抛出
        """
        async with self._lock:
            if job_id not in self._jobs:
                raise JobNotFoundError(f"Job not found: {job_id}")

            job = self._jobs[job_id]
            job["failed_urls"].append({"url": url, "error": error})
            job["updated_at"] = datetime.now(timezone.utc).isoformat()

        logger.info(
            "URL marked as failed: job_id=%s, url=%s, error=%s",
            job_id,
            url,
            error,
        )
