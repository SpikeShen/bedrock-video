"""
service.config 单元测试
"""

import os
from unittest.mock import patch

import pytest

from bedrock_video.config import ServiceConfig
from bedrock_video.core.exceptions import ConfigurationError


class TestServiceConfigFromEnv:
    """ServiceConfig.from_env() 测试"""

    def test_load_with_all_required_vars(self) -> None:
        """必需环境变量齐全时正常加载"""
        env = {
            "AWS_REGION": "us-west-2",
            "AWS_S3_VIDEOS_BUCKET": "my-bucket",
            "AWS_S3_VECTORS_BUCKET": "my-vector-bucket",
        }
        with patch.dict(os.environ, env, clear=False):
            config = ServiceConfig.from_env()

        assert config.aws_region == "us-west-2"
        assert config.s3_bucket == "my-bucket"
        assert config.s3_vector_bucket == "my-vector-bucket"
        # Defaults
        assert config.service_port == 8000
        assert config.segment_duration == 15
        assert config.embedding_dim == 1024

    def test_load_with_optional_overrides(self) -> None:
        """可选环境变量覆盖默认值"""
        env = {
            "AWS_REGION": "us-east-1",
            "AWS_S3_VIDEOS_BUCKET": "b",
            "AWS_S3_VECTORS_BUCKET": "vb",
            "SERVICE_PORT": "9090",
            "SEGMENT_DURATION": "30",
            "EMBEDDING_DIM": "512",
            "MAX_CONCURRENT_CALLS": "10",
            "TOP_K_RESULTS": "20",
        }
        with patch.dict(os.environ, env, clear=False):
            config = ServiceConfig.from_env()

        assert config.service_port == 9090
        assert config.segment_duration == 30
        assert config.embedding_dim == 512
        assert config.max_concurrent_calls == 10
        assert config.top_k_results == 20

    def test_missing_aws_region_raises(self) -> None:
        """缺少 AWS_REGION 时抛出 ConfigurationError"""
        env = {"AWS_S3_VIDEOS_BUCKET": "b", "AWS_S3_VECTORS_BUCKET": "vb"}
        with patch.dict(os.environ, env, clear=True):
            with pytest.raises(ConfigurationError, match="AWS_REGION"):
                ServiceConfig.from_env()

    def test_missing_s3_bucket_raises(self) -> None:
        """缺少 AWS_S3_VIDEOS_BUCKET 时抛出 ConfigurationError"""
        env = {"AWS_REGION": "us-east-1", "AWS_S3_VECTORS_BUCKET": "vb"}
        with patch.dict(os.environ, env, clear=True):
            with pytest.raises(ConfigurationError, match="AWS_S3_VIDEOS_BUCKET"):
                ServiceConfig.from_env()

    def test_missing_vector_bucket_raises(self) -> None:
        """缺少 AWS_S3_VECTORS_BUCKET 时抛出 ConfigurationError"""
        env = {"AWS_REGION": "us-east-1", "AWS_S3_VIDEOS_BUCKET": "b"}
        with patch.dict(os.environ, env, clear=True):
            with pytest.raises(ConfigurationError, match="AWS_S3_VECTORS_BUCKET"):
                ServiceConfig.from_env()

    def test_missing_all_required_raises(self) -> None:
        """所有必需变量缺失时抛出 ConfigurationError"""
        with patch.dict(os.environ, {}, clear=True):
            with pytest.raises(ConfigurationError):
                ServiceConfig.from_env()
