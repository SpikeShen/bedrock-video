"""
service.core.config 单元测试
"""

import os
from unittest.mock import patch

from bedrock_video.core.config import AWSConfig, EmbeddingConfig, VideoProcessingConfig


class TestAWSConfig:
    """AWSConfig 测试"""

    def test_defaults(self) -> None:
        cfg = AWSConfig()
        assert cfg.region_name == "us-east-1"
        assert cfg.s3_prefix == "nova-video-segments"

    def test_from_env(self) -> None:
        env = {
            "AWS_REGION": "us-west-2",
            "AWS_ACCESS_KEY_ID": "AKID",
            "AWS_SECRET_ACCESS_KEY": "SECRET",
            "AWS_S3_VIDEOS_BUCKET": "my-bucket",
        }
        with patch.dict(os.environ, env, clear=False):
            cfg = AWSConfig.from_env()

        assert cfg.region_name == "us-west-2"
        assert cfg.access_key_id == "AKID"
        assert cfg.secret_access_key == "SECRET"
        assert cfg.s3_bucket == "my-bucket"

    def test_from_env_with_profile(self) -> None:
        env = {"AWS_PROFILE": "dev-profile"}
        with patch.dict(os.environ, env, clear=False):
            cfg = AWSConfig.from_env()
        assert cfg.profile_name == "dev-profile"


class TestEmbeddingConfig:
    """EmbeddingConfig 测试"""

    def test_defaults(self) -> None:
        cfg = EmbeddingConfig()
        assert cfg.embedding_dim == 1024
        assert cfg.max_concurrent_calls == 5
        assert cfg.model_id == "amazon.nova-2-multimodal-embeddings-v1:0"

    def test_custom_values(self) -> None:
        cfg = EmbeddingConfig(embedding_dim=512, max_concurrent_calls=10)
        assert cfg.embedding_dim == 512
        assert cfg.max_concurrent_calls == 10


class TestVideoProcessingConfig:
    """VideoProcessingConfig 测试"""

    def test_defaults(self) -> None:
        cfg = VideoProcessingConfig()
        assert cfg.segment_duration == 15
        assert cfg.max_file_size_mb == 25
        assert "mp4" in cfg.supported_formats
