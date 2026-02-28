"""
服务配置模块

管理 Video Analysis Service 的运行时配置，支持从环境变量加载。
"""

import os
import logging
from dataclasses import dataclass

from .core.exceptions import ConfigurationError

logger = logging.getLogger(__name__)


@dataclass
class ServiceConfig:
    """服务配置

    包含 Video Analysis Service 运行所需的全部配置参数。
    必需参数缺失时抛出 ConfigurationError。

    Attributes:
        aws_region: AWS 区域
        s3_bucket: S3 存储桶名称
        s3_vector_bucket: S3 Vectors 存储桶名称
        service_port: 服务端口（默认 8000）
        segment_duration: 视频分段时长（秒，默认 15）
        embedding_dim: 嵌入向量维度（默认 1024）
        max_concurrent_calls: 最大并发调用数（默认 5）
        top_k_results: 检索返回的 top-k 结果数（默认 10）
    """
    aws_region: str
    s3_bucket: str
    s3_vector_bucket: str
    service_port: int = 8000
    segment_duration: int = 15
    embedding_dim: int = 1024
    max_concurrent_calls: int = 5
    top_k_results: int = 10

    @classmethod
    def from_env(cls) -> 'ServiceConfig':
        """从环境变量加载配置

        必需环境变量:
            AWS_REGION: AWS 区域
            AWS_S3_VIDEOS_BUCKET: S3 存储桶名称
            AWS_S3_VECTORS_BUCKET: S3 Vectors 存储桶名称

        可选环境变量:
            SERVICE_PORT: 服务端口（默认 8000）
            SEGMENT_DURATION: 视频分段时长（默认 15）
            EMBEDDING_DIM: 嵌入向量维度（默认 1024）
            MAX_CONCURRENT_CALLS: 最大并发调用数（默认 5）
            TOP_K_RESULTS: 检索 top-k 结果数（默认 10）

        Returns:
            ServiceConfig: 配置对象

        Raises:
            ConfigurationError: 缺少必需的环境变量
        """
        # Check required environment variables
        required_vars = {
            'AWS_REGION': os.getenv('AWS_REGION'),
            'AWS_S3_VIDEOS_BUCKET': os.getenv('AWS_S3_VIDEOS_BUCKET'),
            'AWS_S3_VECTORS_BUCKET': os.getenv('AWS_S3_VECTORS_BUCKET'),
        }

        missing = [k for k, v in required_vars.items() if not v]
        if missing:
            msg = f"Missing required environment variables: {', '.join(missing)}"
            logger.error(msg)
            raise ConfigurationError(msg)

        return cls(
            aws_region=required_vars['AWS_REGION'],
            s3_bucket=required_vars['AWS_S3_VIDEOS_BUCKET'],
            s3_vector_bucket=required_vars['AWS_S3_VECTORS_BUCKET'],
            service_port=int(os.getenv('SERVICE_PORT', '8000')),
            segment_duration=int(os.getenv('SEGMENT_DURATION', '15')),
            embedding_dim=int(os.getenv('EMBEDDING_DIM', '1024')),
            max_concurrent_calls=int(os.getenv('MAX_CONCURRENT_CALLS', '5')),
            top_k_results=int(os.getenv('TOP_K_RESULTS', '10')),
        )
