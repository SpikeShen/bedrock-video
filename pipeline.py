"""
流水线编排器

协调完整的异步视频分析流水线，包括去重检查、视频下载、上传、分段、
向量化、语义检索和结果写入。由后台 worker 调用执行单个 Job。
"""

import asyncio
import logging
import os
import tempfile
import time
import traceback
from typing import Any, List, Optional, Protocol

import numpy as np

from .config import ServiceConfig
from .job_store import JobStore
from .video_downloader import VideoDownloader
from .video_uploader import VideoUploader
from .core.s3_vector_backend import S3VectorBackend
from .core.models import ContentType, EmbeddingMetadata, VideoSegment
from .core.video_embedding_generator import VideoEmbeddingGenerator
from .core.video_processor import VideoProcessor

logger = logging.getLogger(__name__)


class ResultWriterProtocol(Protocol):
    """ResultWriter 鸭子类型协议

    任何实现了 write_results 异步方法的对象均可作为 result_writer 使用。
    """

    async def write_results(
        self,
        job_id: str,
        mission_id: str,
        prompt: str,
        search_results: list,
        analysis: Optional[str] = None,
    ) -> str: ...


class PipelineOrchestrator:
    """流水线编排器

    协调单个 Job 的完整异步视频分析流水线：
    1. 检查 missionId 去重（S3 Vectors index 是否已存在）
    2. 下载视频
    3. 上传视频至 S3
    4. 视频分段
    5. 生成嵌入向量并存储至 S3 Vectors
    6. 语义检索
    7. 写入结果 JSON
    8. 更新任务状态为 completed

    Attributes:
        config: 服务配置
        downloader: 视频下载器
        uploader: 视频上传器
        processor: 视频处理器（复用主项目）
        embedding_generator: 嵌入向量生成器（复用主项目）
        vector_backend: S3 Vectors 后端（复用主项目）
        job_store: 任务状态存储
        result_writer: 结果写入器
    """

    def __init__(
        self,
        config: ServiceConfig,
        downloader: VideoDownloader,
        uploader: VideoUploader,
        processor: VideoProcessor,
        embedding_generator: VideoEmbeddingGenerator,
        vector_backend: S3VectorBackend,
        job_store: JobStore,
        result_writer: Any,
    ) -> None:
        """初始化流水线编排器

        Args:
            config: 服务配置对象
            downloader: 视频下载器实例
            uploader: 视频上传器实例
            processor: 视频处理器实例（复用主项目 VideoProcessor）
            embedding_generator: 嵌入向量生成器实例（复用主项目）
            vector_backend: S3 Vectors 后端实例（复用主项目）
            job_store: 任务状态存储实例
            result_writer: 结果写入器（需实现 async write_results 方法）
        """
        self.config = config
        self.downloader = downloader
        self.uploader = uploader
        self.processor = processor
        self.embedding_generator = embedding_generator
        self.vector_backend = vector_backend
        self.job_store = job_store
        self.result_writer = result_writer

        logger.info("PipelineOrchestrator initialized")

    async def run(self, job_id: str) -> None:
        """执行完整的视频分析流水线

        根据 job_id 从 JobStore 获取任务元数据，依次执行各阶段。
        如果 missionId 已有向量数据，跳过下载/上传/分段/向量化，直接检索。
        任何未处理异常都会将任务标记为 failed。

        Args:
            job_id: 任务唯一标识符
        """
        try:
            # Fetch job metadata
            job = await self.job_store.get_job(job_id)
            mission_id = job["missionId"]
            video_list = job["video_list"]
            prompt = job["prompt"]

            logger.info(
                "Pipeline started: job_id=%s, mission_id=%s, videos=%d",
                job_id, mission_id, len(video_list),
            )

            # Create a per-mission S3VectorBackend instance
            mission_index_name = f"mission-{mission_id}"
            mission_backend = self._create_mission_backend(mission_index_name)

            # Step 1: Check mission deduplication
            mission_exists = await self._check_mission_exists(mission_backend)

            if mission_exists:
                logger.info(
                    "Mission already vectorized, skipping to retrieval: "
                    "mission_id=%s", mission_id,
                )
            else:
                # Step 2: Download videos
                await self.job_store.update_status(
                    job_id, "processing", stage="downloading"
                )
                downloaded = await self._download_videos(
                    job_id, video_list
                )

                if not downloaded:
                    raise RuntimeError(
                        "No videos downloaded successfully, cannot proceed"
                    )

                # Step 3: Upload videos to S3
                await self.job_store.update_status(
                    job_id, "processing", stage="uploading"
                )
                uploaded = await self._upload_videos(
                    downloaded, mission_id
                )

                if not uploaded:
                    raise RuntimeError(
                        "No videos uploaded successfully, cannot proceed"
                    )

                # Step 4: Segment videos
                await self.job_store.update_status(
                    job_id, "processing", stage="segmenting"
                )
                segments = await self._segment_videos(uploaded)

                if not segments:
                    raise RuntimeError(
                        "No video segments produced, cannot proceed"
                    )

                # Step 5: Generate embeddings and store in S3 Vectors
                await self.job_store.update_status(
                    job_id, "processing", stage="vectorizing"
                )
                await self._vectorize_and_store(
                    segments, mission_id, mission_backend
                )

            # Step 6: Semantic retrieval
            await self.job_store.update_status(
                job_id, "processing", stage="retrieving"
            )
            search_results = await self._retrieve(
                prompt, mission_backend
            )

            # Step 7: Analyze top segments with Nova 2
            await self.job_store.update_status(
                job_id, "processing", stage="analyzing"
            )
            analysis = await self._analyze_top_segments(
                search_results, prompt
            )

            # Step 8: Write results to S3
            await self.job_store.update_status(
                job_id, "processing", stage="writing_results"
            )
            await self.result_writer.write_results(
                job_id, mission_id, prompt, search_results, analysis
            )

            # Step 9: Mark job as completed
            await self.job_store.update_status(job_id, "completed")

            logger.info("Pipeline completed: job_id=%s", job_id)

        except Exception as e:
            # On unhandled exception: mark job as failed, log stack trace
            error_msg = f"{type(e).__name__}: {str(e)}"
            logger.error(
                "Pipeline failed: job_id=%s, error=%s",
                job_id, error_msg,
            )
            logger.error(traceback.format_exc())

            try:
                await self.job_store.update_status(
                    job_id, "failed", error=error_msg
                )
            except Exception as status_err:
                logger.error(
                    "Failed to update job status to failed: %s",
                    str(status_err),
                )

    def _create_mission_backend(self, index_name: str) -> S3VectorBackend:
        """创建 mission 专用的 S3VectorBackend 实例

        Args:
            index_name: 向量索引名称（格式: mission_{missionId}）

        Returns:
            S3VectorBackend: 配置了 mission 索引的后端实例
        """
        return S3VectorBackend(
            vector_bucket_name=self.config.s3_vector_bucket,
            region=self.config.aws_region,
            index_name=index_name,
            dimension=self.config.embedding_dim,
            distance_metric="cosine",
        )

    async def _check_mission_exists(
        self, mission_backend: S3VectorBackend
    ) -> bool:
        """检查 S3 Vectors 中是否已存在该 missionId 的向量数据

        尝试列出 mission index 中的向量。如果 index 不存在或没有向量，
        返回 False，表示需要执行完整流水线。

        Args:
            mission_backend: mission 专用的 S3VectorBackend 实例

        Returns:
            bool: True 表示已有向量数据，可跳过向量化步骤
        """
        try:
            loop = asyncio.get_event_loop()
            embeddings = await loop.run_in_executor(
                None,
                lambda: mission_backend.list_embeddings(limit=1),
            )
            if embeddings:
                logger.info(
                    "Mission index has existing vectors, count >= 1"
                )
                return True
            return False
        except Exception as e:
            # Index doesn't exist or other error — treat as no vectors
            logger.info(
                "Mission deduplication check: no existing vectors "
                "(reason: %s)", str(e),
            )
            return False

    async def _download_videos(
        self, job_id: str, video_list: List[str]
    ) -> List[str]:
        """下载视频文件到临时目录

        下载失败的 URL 会通过 job_store.mark_url_failed() 记录。

        Args:
            job_id: 任务 ID，用于记录失败 URL
            video_list: 视频 URL 列表

        Returns:
            List[str]: 成功下载的本地文件路径列表
        """
        # Use a persistent temp dir managed by the caller (run method)
        # For now, create one here — the caller should manage cleanup
        self._temp_dir = tempfile.mkdtemp(prefix="pipeline_")

        results = await self.downloader.download_videos(
            video_list, self._temp_dir
        )

        local_paths = []
        for result in results:
            if result.success and result.local_path:
                local_paths.append(result.local_path)
            else:
                # Mark failed URL in job store
                await self.job_store.mark_url_failed(
                    job_id, result.url, result.error or "Unknown error"
                )

        logger.info(
            "Download complete: %d/%d succeeded",
            len(local_paths), len(video_list),
        )
        return local_paths

    async def _upload_videos(
        self, local_paths: List[str], mission_id: str
    ) -> List[dict]:
        """上传视频文件到 S3

        Args:
            local_paths: 本地视频文件路径列表
            mission_id: 任务标识符

        Returns:
            List[dict]: 成功上传的文件信息列表，
                每项包含 local_path 和 s3_uri
        """
        results = await self.uploader.upload_videos(local_paths, mission_id)

        uploaded = []
        for result in results:
            if result.success and result.s3_uri:
                uploaded.append({
                    "local_path": result.local_path,
                    "s3_uri": result.s3_uri,
                })

        logger.info(
            "Upload complete: %d/%d succeeded",
            len(uploaded), len(local_paths),
        )
        return uploaded

    async def _segment_videos(
        self, uploaded: List[dict]
    ) -> List[VideoSegment]:
        """对上传的视频进行分段，切出物理文件并上传到 S3

        VideoProcessor.segment_video() 生成分段元数据，然后对每个分段
        使用 ffmpeg 切出实际的视频片段文件，上传到 S3，设置正确的 s3_uri。

        Args:
            uploaded: 上传成功的文件信息列表

        Returns:
            List[VideoSegment]: 所有视频的分段列表，每个 segment 的 s3_uri
                指向 S3 上对应的片段文件
        """
        import subprocess
        import tempfile
        from pathlib import Path

        loop = asyncio.get_event_loop()
        all_segments: List[VideoSegment] = []

        for item in uploaded:
            local_path = item["local_path"]
            s3_uri = item["s3_uri"]

            try:
                # Step 1: Generate segment metadata
                segments = await loop.run_in_executor(
                    None,
                    self.processor.segment_video,
                    local_path,
                )

                logger.info(
                    "Segmented video: path=%s, segments=%d",
                    local_path, len(segments),
                )

                # Step 2: For each segment, cut the actual file and upload to S3
                for seg in segments:
                    duration = seg.end_time - seg.start_time
                    seg_filename = f"{seg.segment_id}.mp4"
                    seg_local_path = os.path.join(
                        os.path.dirname(local_path), seg_filename
                    )

                    try:
                        # Cut segment using ffmpeg
                        cmd = [
                            "ffmpeg", "-y",
                            "-i", local_path,
                            "-ss", str(seg.start_time),
                            "-t", str(duration),
                            "-c", "copy",
                            seg_local_path,
                        ]
                        result = await loop.run_in_executor(
                            None,
                            lambda c=cmd: subprocess.run(
                                c, capture_output=True, text=True, timeout=60
                            ),
                        )
                        if result.returncode != 0:
                            logger.error(
                                "ffmpeg failed for segment %s: %s",
                                seg.segment_id, result.stderr,
                            )
                            continue

                        # Upload segment file to S3
                        # Parse mission_id from the original s3_uri path
                        # s3_uri format: s3://{bucket}/videos/{mission_id}/{filename}
                        parts = s3_uri.replace("s3://", "").split("/", 1)
                        bucket = parts[0]
                        original_key = parts[1] if len(parts) > 1 else ""
                        # Build segment key: videos/{mission_id}/segments/{seg_filename}
                        key_prefix = "/".join(original_key.split("/")[:2])
                        seg_s3_key = f"{key_prefix}/segments/{seg_filename}"
                        seg_s3_uri = f"s3://{bucket}/{seg_s3_key}"

                        await loop.run_in_executor(
                            None,
                            self.uploader.s3_client.upload_file,
                            seg_local_path,
                            bucket,
                            seg_s3_key,
                        )

                        seg.s3_uri = seg_s3_uri
                        seg.frame_data = None
                        all_segments.append(seg)

                        logger.debug(
                            "Uploaded segment %s -> %s",
                            seg.segment_id, seg_s3_uri,
                        )

                    except Exception as e:
                        logger.error(
                            "Failed to cut/upload segment %s: %s",
                            seg.segment_id, str(e),
                        )
                        continue
                    finally:
                        # Clean up local segment file
                        try:
                            if os.path.exists(seg_local_path):
                                os.remove(seg_local_path)
                        except OSError:
                            pass

            except Exception as e:
                logger.error(
                    "Failed to segment video %s: %s",
                    local_path, str(e),
                )
                continue

        logger.info("Total segments produced and uploaded: %d", len(all_segments))
        return all_segments

    async def _vectorize_and_store(
        self,
        segments: List[VideoSegment],
        mission_id: str,
        mission_backend: S3VectorBackend,
    ) -> None:
        """生成嵌入向量并批量存储至 S3 Vectors

        使用可配置的并发度（默认 5）生成嵌入向量，然后批量存储。
        S3 Vectors 的 batch limit 为 500 vectors/call，由 S3VectorBackend
        的 store_batch() 自动处理分批。

        Args:
            segments: 视频分段列表
            mission_id: 任务标识符
            mission_backend: mission 专用的 S3VectorBackend 实例
        """
        loop = asyncio.get_event_loop()
        max_concurrent = self.config.max_concurrent_calls
        semaphore = asyncio.Semaphore(max_concurrent)

        async def _generate_one(segment: VideoSegment) -> Optional[np.ndarray]:
            """Generate embedding for a single segment with concurrency limit."""
            async with semaphore:
                try:
                    embedding = await loop.run_in_executor(
                        None,
                        self.embedding_generator.generate_video_embedding,
                        segment,
                    )
                    return embedding
                except Exception as e:
                    logger.error(
                        "Failed to generate embedding for segment %s: %s",
                        segment.segment_id, str(e),
                    )
                    return None

        # Generate embeddings concurrently
        tasks = [_generate_one(seg) for seg in segments]
        results = await asyncio.gather(*tasks)

        # Collect successful embeddings and their metadata
        embeddings: List[np.ndarray] = []
        metadata_list: List[EmbeddingMetadata] = []

        for segment, embedding in zip(segments, results):
            if embedding is None:
                continue

            metadata = EmbeddingMetadata(
                content_type=ContentType.VIDEO,
                source_path=segment.s3_uri or segment.video_path,
                timestamp=time.time(),
                embedding_id=segment.segment_id,
                segment_start=segment.start_time,
                segment_end=segment.end_time,
                segment_index=segment.segment_index,
                extra={"missionId": mission_id},
            )
            embeddings.append(embedding)
            metadata_list.append(metadata)

        if not embeddings:
            raise RuntimeError(
                "No embeddings generated successfully, cannot store vectors"
            )

        # Store batch in S3 Vectors (store_batch handles 500-vector splitting)
        logger.info(
            "Storing %d vectors in S3 Vectors index: mission_%s",
            len(embeddings), mission_id,
        )
        await loop.run_in_executor(
            None,
            mission_backend.store_batch,
            embeddings,
            metadata_list,
        )

        logger.info(
            "Vectorization complete: %d/%d segments stored",
            len(embeddings), len(segments),
        )

    async def _retrieve(
        self,
        prompt: str,
        mission_backend: S3VectorBackend,
    ) -> list:
        """语义检索：将 prompt 向量化并查询 S3 Vectors

        使用 Nova MME 的 TEXT_RETRIEVAL 模式生成 prompt 的文本嵌入，
        然后在 mission 的 S3 Vectors index 中查询 top-k 最相似的视频片段。

        Args:
            prompt: 用户查询文本
            mission_backend: mission 专用的 S3VectorBackend 实例

        Returns:
            list: QueryResult 列表，按相似度降序排列
        """
        loop = asyncio.get_event_loop()

        # Generate text embedding for the prompt
        prompt_embedding = await loop.run_in_executor(
            None,
            self.embedding_generator.generate_text_embedding,
            prompt,
        )

        # Query S3 Vectors for top-k similar segments
        top_k = self.config.top_k_results
        results = await loop.run_in_executor(
            None,
            lambda: mission_backend.query(
                query_embedding=prompt_embedding,
                top_k=top_k,
            ),
        )

        logger.info(
            "Retrieval complete: prompt='%s', results=%d",
            prompt[:50], len(results),
        )
        return results

    async def _analyze_top_segments(
        self,
        search_results: list,
        prompt: str,
        top_n: int = 3,
    ) -> Optional[str]:
        """使用 Nova 2 对 top-N 检索片段逐个进行视频理解分析

        Nova 2 Lite 每次请求仅支持 1 个视频输入，因此对每个片段单独调用，
        收集各片段的分析结果后，再做一次文本汇总生成最终结论。

        Args:
            search_results: QueryResult 列表（已按相似度降序排列）
            prompt: 用户查询提示词
            top_n: 取前 N 个片段进行分析，默认 3

        Returns:
            Optional[str]: Nova 2 生成的汇总分析文本，失败时返回 None
        """
        if not search_results:
            logger.warning("No search results to analyze")
            return None

        top_segments = search_results[:top_n]

        # Collect valid S3 URIs
        segment_uris = []
        for qr in top_segments:
            s3_uri = qr.metadata.source_path
            if s3_uri and s3_uri.startswith("s3://"):
                segment_uris.append((s3_uri, qr))
            else:
                logger.warning("Skipping segment with invalid S3 URI: %s", s3_uri)

        if not segment_uris:
            logger.warning("No valid video segments for analysis")
            return None

        logger.info(
            "Analyzing top %d segments with Nova 2 (one-by-one): prompt='%s'",
            len(segment_uris), prompt[:50],
        )

        loop = asyncio.get_event_loop()
        bedrock_client = self.embedding_generator.bedrock_runtime_client
        segment_analyses = []

        # Analyze each segment individually
        for i, (s3_uri, qr) in enumerate(segment_uris):
            seg_label = (
                f"片段{i+1} (index={qr.metadata.segment_index}, "
                f"{qr.metadata.segment_start:.1f}s-{qr.metadata.segment_end:.1f}s, "
                f"score={qr.similarity_score:.4f})"
            )
            try:
                response = await loop.run_in_executor(
                    None,
                    lambda uri=s3_uri: bedrock_client.converse(
                        modelId="us.amazon.nova-2-lite-v1:0",
                        messages=[
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "video": {
                                            "format": "mp4",
                                            "source": {
                                                "s3Location": {"uri": uri},
                                            },
                                        }
                                    },
                                    {"text": prompt},
                                ],
                            }
                        ],
                        inferenceConfig={
                            "maxTokens": 2048,
                            "temperature": 0.3,
                        },
                    ),
                )

                text = ""
                for block in response.get("output", {}).get("message", {}).get("content", []):
                    if "text" in block:
                        text += block["text"]

                if text:
                    segment_analyses.append(f"【{seg_label}】\n{text}")
                    logger.info("Segment %d/%d analyzed: %d chars", i + 1, len(segment_uris), len(text))
                else:
                    logger.warning("Segment %d/%d returned empty analysis", i + 1, len(segment_uris))

            except Exception as e:
                logger.error(
                    "Nova 2 analysis failed for segment %d (non-fatal): %s",
                    i + 1, str(e),
                )

        if not segment_analyses:
            logger.warning("All segment analyses failed")
            return None

        # If only one segment, return directly
        if len(segment_analyses) == 1:
            logger.info("Nova 2 analysis complete (single segment): length=%d chars", len(segment_analyses[0]))
            return segment_analyses[0]

        # Summarize multiple segment analyses into a final conclusion
        combined = "\n\n".join(segment_analyses)
        summary_prompt = (
            f"以下是对同一任务中多个视频片段的分别分析结果，请综合这些分析给出最终结论。\n\n"
            f"原始问题：{prompt}\n\n{combined}"
        )

        try:
            response = await loop.run_in_executor(
                None,
                lambda: bedrock_client.converse(
                    modelId="us.amazon.nova-2-lite-v1:0",
                    messages=[
                        {
                            "role": "user",
                            "content": [{"text": summary_prompt}],
                        }
                    ],
                    inferenceConfig={
                        "maxTokens": 2048,
                        "temperature": 0.3,
                    },
                ),
            )

            summary = ""
            for block in response.get("output", {}).get("message", {}).get("content", []):
                if "text" in block:
                    summary += block["text"]

            logger.info("Nova 2 summary complete: length=%d chars", len(summary))
            return summary

        except Exception as e:
            logger.error("Nova 2 summary failed, returning raw analyses: %s", str(e))
            return combined

