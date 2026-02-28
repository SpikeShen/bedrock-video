"""
service.core.exceptions 单元测试
"""

from bedrock_video.core.exceptions import (
    BedrockAPIError,
    ConfigurationError,
    UnsupportedFormatError,
    VectorStoreBackendError,
    VectorStoreConnectionError,
    VectorStoreDimensionError,
    VectorStoreError,
    VideoAnalysisError,
    VideoProcessingError,
)


class TestCoreExceptionHierarchy:
    """核心异常继承关系测试"""

    def test_all_inherit_from_base(self) -> None:
        for exc_cls in [
            VideoProcessingError,
            UnsupportedFormatError,
            BedrockAPIError,
            ConfigurationError,
            VectorStoreError,
        ]:
            assert issubclass(exc_cls, VideoAnalysisError)

    def test_vector_store_sub_exceptions(self) -> None:
        assert issubclass(VectorStoreDimensionError, VectorStoreError)
        assert issubclass(VectorStoreBackendError, VectorStoreError)
        assert issubclass(VectorStoreConnectionError, VectorStoreError)

    def test_raise_and_catch(self) -> None:
        try:
            raise VectorStoreDimensionError("wrong dim")
        except VideoAnalysisError as e:
            assert "wrong dim" in str(e)
