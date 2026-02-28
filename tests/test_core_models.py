"""
service.core.models 单元测试
"""

from bedrock_video.core.models import (
    ContentType,
    EmbeddingMetadata,
    QueryResult,
    VideoInfo,
    VideoSegment,
)


class TestContentType:
    """ContentType 枚举测试"""

    def test_values(self) -> None:
        assert ContentType.VIDEO.value == "video"
        assert ContentType.DOCUMENT.value == "document"
        assert ContentType.IMAGE.value == "image"

    def test_from_value(self) -> None:
        assert ContentType("video") == ContentType.VIDEO


class TestVideoSegment:
    """VideoSegment dataclass 测试"""

    def test_defaults(self) -> None:
        seg = VideoSegment(
            segment_id="s1",
            video_path="/tmp/v.mp4",
            start_time=0.0,
            end_time=15.0,
            segment_index=0,
        )
        assert seg.frame_data is None
        assert seg.s3_uri is None

    def test_with_s3_uri(self) -> None:
        seg = VideoSegment(
            segment_id="s1",
            video_path="/tmp/v.mp4",
            start_time=0.0,
            end_time=15.0,
            segment_index=0,
            s3_uri="s3://bucket/key",
        )
        assert seg.s3_uri == "s3://bucket/key"


class TestVideoInfo:
    """VideoInfo dataclass 测试"""

    def test_creation(self) -> None:
        info = VideoInfo(
            filename="test.mp4",
            file_size=1024,
            duration=30.0,
            width=1920,
            height=1080,
            fps=30.0,
            format="mp4",
        )
        assert info.duration == 30.0


class TestEmbeddingMetadata:
    """EmbeddingMetadata dataclass 测试"""

    def test_video_metadata(self) -> None:
        meta = EmbeddingMetadata(
            content_type=ContentType.VIDEO,
            source_path="s3://b/v.mp4",
            timestamp=1000.0,
            embedding_id="e1",
            segment_start=0.0,
            segment_end=15.0,
            segment_index=0,
        )
        assert meta.page_number is None
        assert meta.extra is None

    def test_with_extra(self) -> None:
        meta = EmbeddingMetadata(
            content_type=ContentType.VIDEO,
            source_path="path",
            timestamp=1.0,
            embedding_id="e1",
            extra={"missionId": "m1"},
        )
        assert meta.extra["missionId"] == "m1"


class TestQueryResult:
    """QueryResult dataclass 测试"""

    def test_creation(self) -> None:
        meta = EmbeddingMetadata(
            content_type=ContentType.VIDEO,
            source_path="path",
            timestamp=1.0,
            embedding_id="e1",
        )
        qr = QueryResult(
            embedding_id="e1",
            similarity_score=0.95,
            metadata=meta,
        )
        assert qr.similarity_score == 0.95
        assert qr.embedding is None
