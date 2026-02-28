"""
核心数据模型（服务本地副本）

从 src/models.py 复制的服务所需模型子集，
使 service/ 可以独立部署，无需依赖 src/。
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional, List, Dict, Any


class ContentType(Enum):
    """内容类型枚举

    区分视频、文档和图片内容类型。

    Values:
        VIDEO: 视频内容
        DOCUMENT: 文档内容
        IMAGE: 图片内容（从文档中提取的图片）
    """
    VIDEO = "video"
    DOCUMENT = "document"
    IMAGE = "image"


@dataclass
class VideoSegment:
    """视频片段

    表示视频的一个时间片段，包含片段的元数据和内容引用。

    Attributes:
        segment_id: 片段唯一标识符
        video_path: 原视频文件路径
        start_time: 起始时间（秒）
        end_time: 结束时间（秒）
        segment_index: 片段索引（从0开始）
        frame_data: Base64 编码的视频数据（用于小文件 ≤ 25MB）
        s3_uri: S3 URI（用于大文件 > 25MB）
    """
    segment_id: str
    video_path: str
    start_time: float
    end_time: float
    segment_index: int
    frame_data: Optional[bytes] = None
    s3_uri: Optional[str] = None


@dataclass
class VideoInfo:
    """视频元信息

    包含视频文件的基本属性和技术参数。

    Attributes:
        filename: 文件名
        file_size: 文件大小（字节）
        duration: 总时长（秒）
        width: 视频宽度（像素）
        height: 视频高度（像素）
        fps: 帧率（帧/秒）
        format: 视频格式（如 mp4, mov）
    """
    filename: str
    file_size: int
    duration: float
    width: int
    height: int
    fps: float
    format: str


@dataclass
class EmbeddingMetadata:
    """嵌入向量元数据

    包含与嵌入向量关联的所有上下文信息。

    Attributes:
        content_type: 内容类型（视频或文档）
        source_path: 原始文件路径
        timestamp: 创建时间戳（Unix 时间戳）
        embedding_id: 唯一标识符
        segment_start: 视频片段起始时间（秒，仅视频）
        segment_end: 视频片段结束时间（秒，仅视频）
        segment_index: 视频片段索引（仅视频）
        page_number: 页码（仅文档）
        chunk_index: 块索引（仅文档）
        extra: 可扩展的额外元数据字典
    """
    content_type: ContentType
    source_path: str
    timestamp: float
    embedding_id: str
    # 视频特定字段
    segment_start: Optional[float] = None
    segment_end: Optional[float] = None
    segment_index: Optional[int] = None
    # 文档特定字段
    page_number: Optional[int] = None
    chunk_index: Optional[int] = None
    # 额外元数据
    extra: Optional[Dict[str, Any]] = None


@dataclass
class QueryResult:
    """查询结果

    封装向量相似性搜索的结果。

    Attributes:
        embedding_id: 匹配的嵌入向量ID
        similarity_score: 相似度分数（0-1，越高越相似）
        metadata: 完整的元数据对象
        embedding: 可选的原始向量（用于进一步处理）
    """
    embedding_id: str
    similarity_score: float
    metadata: EmbeddingMetadata
    embedding: Optional[List[float]] = None
