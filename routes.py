"""
API 路由定义

定义 Video Analysis Service 的 REST API 端点：
- POST /api/v1/analyze: 提交视频分析任务
- GET /api/v1/jobs/{job_id}: 查询任务状态和结果
"""

import json
import logging
from typing import Callable, Coroutine, Any

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from .exceptions import JobNotFoundError
from .job_store import JobStore
from .models import (
    JobStatusResponse,
    TaskSubmitRequest,
    TaskSubmitResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1")


async def _default_process_job(job_id: str, job_store: JobStore) -> None:
    """默认的后台任务处理占位函数

    将在 task 10 中被实际的 pipeline 处理函数替换。

    Args:
        job_id: 任务唯一标识符
        job_store: 任务状态存储
    """
    logger.info("Background processing placeholder called for job_id=%s", job_id)


# Module-level reference to the background processing function.
# Replaced at startup via set_process_job_fn() once the pipeline is wired.
_process_job_fn: Callable[..., Coroutine[Any, Any, None]] = _default_process_job


def set_process_job_fn(fn: Callable[..., Coroutine[Any, Any, None]]) -> None:
    """设置后台任务处理函数

    在应用启动时调用，注入实际的 pipeline 处理函数。

    Args:
        fn: 异步处理函数，签名为 (job_id: str, job_store: JobStore) -> None
    """
    global _process_job_fn
    _process_job_fn = fn
    logger.info("Background process_job function registered")


def get_job_store(request: Request) -> JobStore:
    """从 app.state 获取 JobStore 实例

    Args:
        request: FastAPI 请求对象

    Returns:
        JobStore: 任务状态存储实例
    """
    return request.app.state.job_store


@router.post("/analyze", response_model=TaskSubmitResponse)
async def submit_task(
    request: Request,
    background_tasks: BackgroundTasks,
) -> TaskSubmitResponse:
    """提交视频分析任务

    验证请求体，创建任务，入队后台处理，立即返回 job_id。

    Args:
        request: FastAPI 请求对象
        background_tasks: FastAPI 后台任务管理器

    Returns:
        TaskSubmitResponse: 包含 job_id 的响应
    """
    # Parse and validate request body manually to return 400 instead of 422
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"detail": "Invalid JSON request body"},
        )

    try:
        task_request = TaskSubmitRequest(**body)
    except ValidationError as e:
        # Extract field-specific error messages
        errors = e.errors()
        if errors:
            first_error = errors[0]
            field = first_error["loc"][-1] if first_error.get("loc") else "unknown"
            msg = first_error.get("msg", "Validation error")
            return JSONResponse(
                status_code=400,
                content={"detail": f"{field}: {msg}"},
            )
        return JSONResponse(
            status_code=400,
            content={"detail": "Invalid request body"},
        )

    job_store = get_job_store(request)

    # Create job in store with pending status
    job_id = await job_store.create_job(
        mission_id=task_request.missionId,
        video_list=task_request.videoList,
        prompt=task_request.prompt,
    )

    # Enqueue background processing
    background_tasks.add_task(_process_job_fn, job_id, job_store)

    logger.info(
        "Task submitted: job_id=%s, missionId=%s",
        job_id,
        task_request.missionId,
    )

    return TaskSubmitResponse(job_id=job_id)


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
async def query_job_status(
    job_id: str,
    request: Request,
) -> JobStatusResponse:
    """查询任务状态和结果

    根据 job_id 查询任务当前状态，completed 时附带结果。

    Args:
        job_id: 任务唯一标识符
        request: FastAPI 请求对象

    Returns:
        JobStatusResponse: 任务状态响应

    Raises:
        HTTP 404: 当 job_id 不存在时
    """
    job_store = get_job_store(request)

    try:
        job = await job_store.get_job(job_id)
    except JobNotFoundError:
        return JSONResponse(
            status_code=404,
            content={"detail": f"Job not found: {job_id}"},
        )

    status = job["status"]

    if status == "completed":
        # Read result JSON from S3
        result = None
        try:
            s3_client = request.app.state.s3_client
            s3_bucket = request.app.state.s3_bucket
            s3_key = f"results/{job_id}/result.json"
            response = s3_client.get_object(Bucket=s3_bucket, Key=s3_key)
            result = json.loads(response["Body"].read().decode("utf-8"))
        except Exception:
            logger.warning(
                "Failed to read result from S3 for job_id=%s, "
                "falling back to job metadata",
                job_id,
            )
            result = job.get("result")

        return JobStatusResponse(
            job_id=job_id,
            status=status,
            message="Job completed successfully",
            result=result,
        )

    if status == "failed":
        return JobStatusResponse(
            job_id=job_id,
            status=status,
            message=job.get("error_message", "Job failed"),
        )

    # pending, processing, or stage statuses (downloading, uploading, etc.)
    stage = job.get("processing_stage")
    if stage:
        message = f"Job is {status} (stage: {stage})"
    else:
        message = f"Job is {status}"

    return JobStatusResponse(
        job_id=job_id,
        status=status,
        message=message,
    )
