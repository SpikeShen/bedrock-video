"""
核心配置模块（服务本地副本）

从 config/config.py 复制的服务所需配置子集，
使 service/ 可以独立部署，无需依赖 config/。
"""

import os
from typing import Optional
from dataclasses import dataclass


@dataclass
class AWSConfig:
    """AWS 配置"""
    region_name: str = "us-east-1"
    access_key_id: Optional[str] = None
    secret_access_key: Optional[str] = None
    profile_name: Optional[str] = None
    s3_bucket: Optional[str] = None
    s3_prefix: str = "nova-video-segments"

    @classmethod
    def from_env(cls) -> "AWSConfig":
        """
        从环境变量读取 AWS 配置

        环境变量:
            AWS_REGION: AWS 区域
            AWS_ACCESS_KEY_ID: AWS 访问密钥 ID
            AWS_SECRET_ACCESS_KEY: AWS 秘密访问密钥
            AWS_PROFILE: AWS CLI 配置文件名称
            AWS_S3_VIDEOS_BUCKET: S3 存储桶名称（用于视频片段上传）
            AWS_S3_PREFIX: S3 对象前缀（默认: nova-video-segments）

        返回:
            AWSConfig: AWS 配置对象
        """
        return cls(
            region_name=os.environ.get("AWS_REGION", "us-east-1"),
            access_key_id=os.environ.get("AWS_ACCESS_KEY_ID"),
            secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY"),
            profile_name=os.environ.get("AWS_PROFILE"),
            s3_bucket=os.environ.get("AWS_S3_VIDEOS_BUCKET"),
            s3_prefix=os.environ.get("AWS_S3_PREFIX", "nova-video-segments")
        )


@dataclass
class VideoProcessingConfig:
    """视频处理配置"""
    segment_duration: int = 15  # 片段时长（秒）
    max_file_size_mb: int = 25  # 文件大小阈值（MB）
    supported_formats: tuple = (
        "mp4", "mov", "mkv", "webm", "flv", "mpg", "wmv", "3gp"
    )


@dataclass
class EmbeddingConfig:
    """嵌入向量配置"""
    model_id: str = "amazon.nova-2-multimodal-embeddings-v1:0"
    embedding_dim: int = 1024  # 向量维度 (256, 384, 1024, 3072)
    embedding_mode: str = "AUDIO_VIDEO_COMBINED"  # 或 AUDIO_VIDEO_SEPARATE
    max_retries: int = 3  # API 调用最大重试次数
    retry_delay: float = 1.0  # 初始重试延迟（秒）
    timeout: int = 300  # API 调用超时（秒）
    async_threshold: int = 120  # 使用异步 API 的视频时长阈值（秒）
    max_concurrent_calls: int = 5  # 最大并发 API 调用数
