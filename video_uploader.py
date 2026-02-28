"""
视频上传器

将本地视频文件上传至 AWS S3 Bucket，支持重试和指数退避。
"""

import asyncio
import logging
import os
from typing import List

import boto3

from .exceptions import UploadError
from .models import UploadResult

logger = logging.getLogger(__name__)

# Retry configuration
MAX_RETRIES = 3
BASE_DELAY = 1.0
BACKOFF_FACTOR = 2.0


class VideoUploader:
    """视频上传器

    将本地视频文件上传至 AWS S3 Bucket，按 missionId 组织存储路径。
    支持自动重试和指数退避。

    Attributes:
        s3_client: boto3 S3 客户端
        bucket_name: S3 存储桶名称
    """

    def __init__(self, s3_client, bucket_name: str):
        """初始化视频上传器

        Args:
            s3_client: boto3 S3 客户端实例
            bucket_name: S3 存储桶名称（从 ServiceConfig 读取）
        """
        self.s3_client = s3_client
        self.bucket_name = bucket_name

    async def upload_videos(
        self, file_paths: List[str], mission_id: str
    ) -> List[UploadResult]:
        """上传视频文件到 S3

        将本地视频文件列表上传至 S3 存储桶，存储路径为
        videos/{mission_id}/{filename}。每个文件独立重试，
        单个文件失败不影响其他文件的上传。

        Args:
            file_paths: 本地视频文件路径列表
            mission_id: 任务标识符，用于 S3 路径前缀

        Returns:
            List[UploadResult]: 每个文件的上传结果列表，
                成功的包含 s3_uri，失败的包含 error 信息
        """
        results: List[UploadResult] = []

        for file_path in file_paths:
            result = await self._upload_single(file_path, mission_id)
            results.append(result)

        return results

    async def _upload_single(
        self, file_path: str, mission_id: str
    ) -> UploadResult:
        """上传单个视频文件，含重试逻辑

        对 S3 上传错误进行最多 MAX_RETRIES 次重试，
        使用指数退避策略。

        Args:
            file_path: 本地文件路径
            mission_id: 任务标识符

        Returns:
            UploadResult: 上传结果
        """
        filename = os.path.basename(file_path)
        s3_key = f"videos/{mission_id}/{filename}"
        s3_uri = f"s3://{self.bucket_name}/{s3_key}"
        last_error: str = ""

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                logger.info(
                    "Uploading video to S3: path=%s, key=%s, attempt=%d/%d",
                    file_path, s3_key, attempt, MAX_RETRIES,
                )

                # Run boto3 sync upload in executor to avoid blocking event loop
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None,
                    self.s3_client.upload_file,
                    file_path,
                    self.bucket_name,
                    s3_key,
                )

                logger.info(
                    "Upload succeeded: path=%s, s3_uri=%s",
                    file_path, s3_uri,
                )

                return UploadResult(
                    local_path=file_path,
                    s3_uri=s3_uri,
                    success=True,
                )

            except Exception as e:
                last_error = f"S3 upload error: {str(e)}"
                logger.warning(
                    "Error uploading %s (attempt %d/%d): %s",
                    file_path, attempt, MAX_RETRIES, last_error,
                )

            # Exponential backoff before next retry (skip after last attempt)
            if attempt < MAX_RETRIES:
                delay = BASE_DELAY * (BACKOFF_FACTOR ** (attempt - 1))
                logger.debug(
                    "Retrying in %.1f seconds: path=%s", delay, file_path,
                )
                await asyncio.sleep(delay)

        # All retries exhausted
        logger.error(
            "Upload failed after %d retries: path=%s, error=%s",
            MAX_RETRIES, file_path, last_error,
        )

        return UploadResult(
            local_path=file_path,
            s3_uri=None,
            success=False,
            error=last_error,
        )
