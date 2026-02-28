"""
核心异常类（服务本地副本）

从 src/exceptions.py 复制的服务所需异常子集，
使 service/ 可以独立部署，无需依赖 src/。
"""


class VideoAnalysisError(Exception):
    """
    基础异常类

    所有视频分析系统的自定义异常都继承自此类。
    """
    pass


class UnsupportedFormatError(VideoAnalysisError):
    """
    不支持的视频格式异常

    当视频文件格式不在支持列表中时抛出。
    支持的格式：MP4、MOV、MKV、WEBM、FLV、MPG、WMV、3GP
    """
    pass


class VideoProcessingError(VideoAnalysisError):
    """
    视频处理错误

    在视频读取、分段或处理过程中发生错误时抛出。
    """
    pass


class BedrockAPIError(VideoAnalysisError):
    """
    Bedrock API 调用错误

    在调用 AWS Bedrock API 时发生错误时抛出。
    包括：认证错误、网络错误、API 限流、超时等。
    """
    pass


class ConfigurationError(VideoAnalysisError):
    """
    配置错误

    在系统配置无效或缺失时抛出。
    包括：AWS 凭证错误、区域配置错误、参数验证错误等。
    """
    pass


class VectorStoreError(VideoAnalysisError):
    """
    向量存储错误

    在向量存储操作（添加、搜索、持久化）时发生错误时抛出。
    """
    pass


class VectorStoreDimensionError(VectorStoreError):
    """
    向量维度错误

    当向量维度不符合预期（应为 1024 维）时抛出。
    """
    pass


class VectorStoreBackendError(VectorStoreError):
    """
    后端操作错误

    在向量存储后端执行操作时发生错误时抛出。
    包括：存储失败、查询失败、索引损坏等。
    """
    pass


class VectorStoreConnectionError(VectorStoreError):
    """
    后端连接错误

    在连接向量存储后端时发生错误时抛出。
    包括：网络错误、认证失败、服务不可用等。
    """
    pass
