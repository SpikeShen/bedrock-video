"""
service.exceptions 单元测试
"""

from bedrock_video.core.exceptions import ConfigurationError, VideoAnalysisError
from bedrock_video.exceptions import (
    DownloadError,
    JobNotFoundError,
    ServiceConfigError,
    UploadError,
)


class TestExceptionHierarchy:
    """异常继承关系测试"""

    def test_service_config_error_inherits_configuration_error(self) -> None:
        assert issubclass(ServiceConfigError, ConfigurationError)

    def test_download_error_inherits_video_analysis_error(self) -> None:
        assert issubclass(DownloadError, VideoAnalysisError)

    def test_upload_error_inherits_video_analysis_error(self) -> None:
        assert issubclass(UploadError, VideoAnalysisError)

    def test_job_not_found_inherits_video_analysis_error(self) -> None:
        assert issubclass(JobNotFoundError, VideoAnalysisError)

    def test_exception_message_preserved(self) -> None:
        err = DownloadError("connection refused")
        assert str(err) == "connection refused"
