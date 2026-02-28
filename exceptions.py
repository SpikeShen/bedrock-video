"""
服务异常定义

定义 Video Analysis Service 特有的异常类，继承自主项目异常层次结构。
"""

from .core.exceptions import ConfigurationError, VideoAnalysisError


class ServiceConfigError(ConfigurationError):
    """服务配置错误

    当服务配置无效或缺失时抛出。
    继承自 ConfigurationError，用于区分服务层面的配置问题。
    """
    pass


class DownloadError(VideoAnalysisError):
    """视频下载错误

    从外部 OSS URL 下载视频文件失败时抛出。
    包括：网络错误、HTTP 错误、超时等。
    """
    pass


class UploadError(VideoAnalysisError):
    """视频上传错误

    将视频文件上传至 AWS S3 失败时抛出。
    包括：认证错误、权限不足、网络错误等。
    """
    pass


class JobNotFoundError(VideoAnalysisError):
    """任务未找到错误

    当查询的 job_id 在 Job Store 中不存在时抛出。
    """
    pass
