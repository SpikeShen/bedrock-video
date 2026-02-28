"""
service 测试公共 fixtures

提供所有测试模块共享的 mock 对象和配置。
"""

import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bedrock_video.config import ServiceConfig
from bedrock_video.job_store import JobStore


@pytest.fixture
def service_config() -> ServiceConfig:
    """测试用 ServiceConfig"""
    return ServiceConfig(
        aws_region="us-east-1",
        s3_bucket="test-bucket",
        s3_vector_bucket="test-vector-bucket",
        service_port=8000,
        segment_duration=15,
        embedding_dim=1024,
        max_concurrent_calls=2,
        top_k_results=5,
    )


@pytest.fixture
def mock_s3_client() -> MagicMock:
    """Mock boto3 S3 客户端"""
    client = MagicMock()
    client.upload_file = MagicMock()
    client.put_object = MagicMock()
    client.get_object = MagicMock()
    return client


@pytest.fixture
def job_store() -> JobStore:
    """空的 JobStore 实例"""
    return JobStore()
