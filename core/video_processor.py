"""
视频处理模块（服务本地副本）

从 src/video_processor.py 复制，
使 service/ 可以独立部署，无需依赖 src/。
"""

import os
import cv2
import logging
from pathlib import Path
from typing import List

from .models import VideoInfo, VideoSegment
from .exceptions import UnsupportedFormatError, VideoProcessingError
from .config import VideoProcessingConfig

logger = logging.getLogger(__name__)


class VideoProcessor:
    """
    视频处理器

    负责视频文件的验证、元信息提取和分段处理。
    """

    def __init__(self, segment_duration: int = 15):
        """
        初始化视频处理器

        参数:
            segment_duration: 视频片段时长（秒），默认 15 秒
        """
        self.segment_duration = segment_duration
        self.config = VideoProcessingConfig()
        logger.info(f"VideoProcessor initialized with segment_duration={segment_duration}s")

    def validate_video(self, video_path: str) -> bool:
        """
        验证视频文件格式和可读性

        参数:
            video_path: 视频文件路径

        返回:
            bool: 验证是否通过

        异常:
            UnsupportedFormatError: 视频格式不支持
            FileNotFoundError: 文件不存在
            PermissionError: 文件无法访问
            VideoProcessingError: 视频文件无法读取
        """
        logger.info(f"Validating video file: {video_path}")

        # 检查文件是否存在
        if not os.path.exists(video_path):
            error_msg = f"Video file not found: {video_path}"
            logger.error(error_msg)
            raise FileNotFoundError(error_msg)

        # 检查文件是否可读
        if not os.access(video_path, os.R_OK):
            error_msg = f"Cannot read video file: {video_path}"
            logger.error(error_msg)
            raise PermissionError(error_msg)

        # 检查文件格式
        file_extension = Path(video_path).suffix.lower().lstrip('.')
        if file_extension not in self.config.supported_formats:
            error_msg = (
                f"Unsupported video format: {file_extension}. "
                f"Supported formats: {', '.join(self.config.supported_formats)}"
            )
            logger.error(error_msg)
            raise UnsupportedFormatError(error_msg)

        logger.debug(f"Video format validated: {file_extension}")

        # 尝试打开视频文件验证可读性
        cap = cv2.VideoCapture(video_path)
        try:
            if not cap.isOpened():
                error_msg = f"Cannot open video file: {video_path}"
                logger.error(error_msg)
                raise VideoProcessingError(error_msg)

            # 尝试读取第一帧验证视频有效性
            ret, frame = cap.read()
            if not ret or frame is None:
                error_msg = f"Cannot read frames from video: {video_path}"
                logger.error(error_msg)
                raise VideoProcessingError(error_msg)

            logger.info(f"Video validation passed: {video_path}")
            return True
        except Exception as e:
            if isinstance(e, (VideoProcessingError, UnsupportedFormatError, FileNotFoundError, PermissionError)):
                raise
            error_msg = f"Unexpected error validating video {video_path}: {type(e).__name__} - {str(e)}"
            logger.error(error_msg, exc_info=True)
            raise VideoProcessingError(error_msg) from e
        finally:
            cap.release()

    def get_video_info(self, video_path: str) -> VideoInfo:
        """
        获取视频元信息

        参数:
            video_path: 视频文件路径

        返回:
            VideoInfo: 包含时长、分辨率、帧率等信息

        异常:
            VideoProcessingError: 无法获取视频信息
        """
        logger.info(f"Extracting video info from: {video_path}")

        try:
            # 获取文件信息
            file_size = os.path.getsize(video_path)
            filename = os.path.basename(video_path)
            file_extension = Path(video_path).suffix.lower().lstrip('.')

            logger.debug(f"File info: name={filename}, size={file_size} bytes, format={file_extension}")

            # 打开视频文件
            cap = cv2.VideoCapture(video_path)
            try:
                if not cap.isOpened():
                    error_msg = f"Cannot open video file: {video_path}"
                    logger.error(error_msg)
                    raise VideoProcessingError(error_msg)

                # 获取视频属性
                width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                fps = cap.get(cv2.CAP_PROP_FPS)
                frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

                # 计算时长（秒）
                if fps > 0:
                    duration = frame_count / fps
                else:
                    duration = 0.0

                logger.info(
                    f"Video info extracted: duration={duration:.2f}s, "
                    f"resolution={width}x{height}, fps={fps:.2f}, frames={frame_count}"
                )

                return VideoInfo(
                    filename=filename,
                    file_size=file_size,
                    duration=duration,
                    width=width,
                    height=height,
                    fps=fps,
                    format=file_extension
                )
            finally:
                cap.release()

        except VideoProcessingError:
            raise
        except Exception as e:
            error_msg = f"Failed to get video info for {video_path}: {type(e).__name__} - {str(e)}"
            logger.error(error_msg, exc_info=True)
            raise VideoProcessingError(error_msg) from e

    def should_use_s3(self, video_path: str) -> bool:
        """
        判断是否应该使用 S3 URI 方式处理视频

        参数:
            video_path: 视频文件路径

        返回:
            bool: True 表示应该使用 S3 URI，False 表示使用 Base64
        """
        file_size = os.path.getsize(video_path)
        threshold_bytes = self.config.max_file_size_mb * 1024 * 1024
        use_s3 = file_size > threshold_bytes

        logger.debug(
            f"File size check: {file_size} bytes "
            f"({'>' if use_s3 else '<='} {threshold_bytes} bytes threshold), "
            f"using {'S3 URI' if use_s3 else 'Base64 encoding'}"
        )

        return use_s3

    def segment_video(self, video_path: str) -> List[VideoSegment]:
        """
        将视频分割成固定时长的片段

        参数:
            video_path: 视频文件路径

        返回:
            List[VideoSegment]: 视频片段列表

        异常:
            VideoProcessingError: 视频分段失败
        """
        logger.info(f"Segmenting video: {video_path} with segment_duration={self.segment_duration}s")

        try:
            # 获取视频信息
            video_info = self.get_video_info(video_path)

            # 计算片段数量
            num_segments = int(video_info.duration / self.segment_duration)
            if video_info.duration % self.segment_duration > 0:
                num_segments += 1  # 包含最后一个不完整片段

            logger.info(
                f"Video duration: {video_info.duration:.2f}s, "
                f"will create {num_segments} segments"
            )

            # 判断使用 Base64 还是 S3 URI
            use_s3 = self.should_use_s3(video_path)

            # 创建片段列表
            segments = []
            for i in range(num_segments):
                start_time = i * self.segment_duration
                end_time = min((i + 1) * self.segment_duration, video_info.duration)

                if use_s3:
                    # 大文件：使用 S3 URI，不提取数据
                    segment = VideoSegment(
                        segment_id=f"{Path(video_path).stem}_seg_{i:04d}",
                        video_path=video_path,
                        start_time=start_time,
                        end_time=end_time,
                        segment_index=i,
                        frame_data=None,
                        s3_uri=f"s3://nova-video-segments/{Path(video_path).stem}_seg_{i:04d}.mp4"
                    )
                else:
                    # 小文件：提取视频片段数据
                    segment_data = self._extract_segment_data(video_path, start_time, end_time)
                    segment = VideoSegment(
                        segment_id=f"{Path(video_path).stem}_seg_{i:04d}",
                        video_path=video_path,
                        start_time=start_time,
                        end_time=end_time,
                        segment_index=i,
                        frame_data=segment_data,
                        s3_uri=None
                    )

                segments.append(segment)

                if use_s3:
                    logger.debug(
                        f"Created segment {i+1}/{num_segments}: "
                        f"[{start_time:.2f}s - {end_time:.2f}s] "
                        f"(duration: {end_time - start_time:.2f}s, using S3 URI)"
                    )
                else:
                    logger.debug(
                        f"Created segment {i+1}/{num_segments}: "
                        f"[{start_time:.2f}s - {end_time:.2f}s] "
                        f"(duration: {end_time - start_time:.2f}s, size: {len(segment_data)} bytes)"
                    )

            logger.info(f"Successfully created {len(segments)} video segments")
            return segments

        except Exception as e:
            if isinstance(e, VideoProcessingError):
                raise
            error_msg = f"Failed to segment video {video_path}: {type(e).__name__} - {str(e)}"
            logger.error(error_msg, exc_info=True)
            raise VideoProcessingError(error_msg) from e

    def _extract_segment_data(self, video_path: str, start_time: float, end_time: float) -> bytes:
        """
        使用 ffmpeg 提取视频片段数据

        参数:
            video_path: 视频文件路径
            start_time: 开始时间（秒）
            end_time: 结束时间（秒）

        返回:
            bytes: 视频片段的二进制数据

        异常:
            VideoProcessingError: 片段提取失败
        """
        import subprocess
        import tempfile

        try:
            # 创建临时文件存储片段
            with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as temp_file:
                temp_path = temp_file.name

            # 使用 ffmpeg 提取片段
            duration = end_time - start_time
            cmd = [
                'ffmpeg',
                '-i', video_path,
                '-ss', str(start_time),
                '-t', str(duration),
                '-c', 'copy',  # 复制编码，不重新编码
                '-y',  # 覆盖输出文件
                temp_path
            ]

            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60
            )

            if result.returncode != 0:
                error_msg = f"ffmpeg failed: {result.stderr}"
                logger.error(error_msg)
                raise VideoProcessingError(error_msg)

            # 读取片段数据
            with open(temp_path, 'rb') as f:
                segment_data = f.read()

            # 删除临时文件
            Path(temp_path).unlink()

            return segment_data

        except subprocess.TimeoutExpired:
            error_msg = f"ffmpeg timeout extracting segment [{start_time}s - {end_time}s]"
            logger.error(error_msg)
            raise VideoProcessingError(error_msg)
        except Exception as e:
            error_msg = f"Failed to extract segment [{start_time}s - {end_time}s]: {str(e)}"
            logger.error(error_msg)
            raise VideoProcessingError(error_msg) from e
