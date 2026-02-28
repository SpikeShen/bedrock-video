"""
服务数据模型

定义 Video Analysis Service 的 API 请求/响应模型（Pydantic）和内部数据模型（dataclass）。
"""

from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any

from pydantic import BaseModel, field_validator


# ============================================================================
# API Models (Pydantic)
# ============================================================================


class TaskSubmitRequest(BaseModel):
    """任务提交请求

    API 客户端提交视频分析任务的请求体。

    Attributes:
        missionId: 任务标识符，用于去重判断（非空）
        videoList: 视频 URL 列表（非空）
        prompt: 查询提示词（非空）
    """
    missionId: str
    videoList: List[str]
    prompt: str

    @field_validator('missionId')
    @classmethod
    def mission_id_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError('missionId must not be empty')
        return v

    @field_validator('videoList')
    @classmethod
    def video_list_not_empty(cls, v: List[str]) -> List[str]:
        if not v:
            raise ValueError('videoList must not be empty')
        return v

    @field_validator('prompt')
    @classmethod
    def prompt_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError('prompt must not be empty')
        return v


class TaskSubmitResponse(BaseModel):
    """任务提交响应

    Attributes:
        job_id: 任务唯一标识符
    """
    job_id: str


class JobStatusResponse(BaseModel):
    """任务状态查询响应

    Attributes:
        job_id: 任务唯一标识符
        status: 任务状态（pending/processing/completed/failed）
        message: 状态描述信息
        result: 分析结果（仅 completed 状态）
    """
    job_id: str
    status: str
    message: Optional[str] = None
    result: Optional[Dict[str, Any]] = None


# ============================================================================
# Internal Models (dataclass)
# ============================================================================


@dataclass
class DownloadResult:
    """视频下载结果

    Attributes:
        url: 原始视频 URL
        local_path: 本地文件路径（下载失败时为 None）
        success: 是否下载成功
        error: 错误信息（成功时为 None）
    """
    url: str
    local_path: Optional[str] = None
    success: bool = False
    error: Optional[str] = None


@dataclass
class UploadResult:
    """视频上传结果

    Attributes:
        local_path: 本地文件路径
        s3_uri: S3 URI（上传失败时为 None）
        success: 是否上传成功
        error: 错误信息（成功时为 None）
    """
    local_path: str
    s3_uri: Optional[str] = None
    success: bool = False
    error: Optional[str] = None
