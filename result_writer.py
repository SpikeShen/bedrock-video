"""
结果写入器

将语义检索结果序列化为 JSON 并写入 S3，支持结果读取。
"""

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class ResultWriter:
    """结果写入器

    将检索结果序列化为 JSON 文件并上传至 S3 Bucket，
    同时支持从 S3 读取已写入的结果。

    Attributes:
        s3_client: boto3 S3 客户端
        bucket_name: S3 存储桶名称
    """

    def __init__(self, s3_client: Any, bucket_name: str) -> None:
        """初始化结果写入器

        Args:
            s3_client: boto3 S3 客户端实例
            bucket_name: S3 存储桶名称（从 ServiceConfig 读取）
        """
        self.s3_client = s3_client
        self.bucket_name = bucket_name

    async def write_results(
        self,
        job_id: str,
        mission_id: str,
        prompt: str,
        search_results: list,
        analysis: Optional[str] = None,
    ) -> str:
        """将检索结果写入 S3

        将 search_results 序列化为 JSON 并上传至
        s3://{bucket}/results/{job_id}/result.json。

        Args:
            job_id: 任务唯一标识符
            mission_id: 任务标识符
            prompt: 查询提示词
            search_results: QueryResult 对象列表
            analysis: Nova 2 视频理解分析结论（可选）

        Returns:
            str: 写入文件的 S3 URI

        Raises:
            Exception: S3 写入失败时，异常直接向上传播由调用方处理
        """
        s3_key = f"results/{job_id}/result.json"
        s3_uri = f"s3://{self.bucket_name}/{s3_key}"

        # Build result list from QueryResult objects
        results_list = []
        for qr in search_results:
            entry: Dict[str, Any] = {
                "video_url": qr.metadata.source_path,
                "segment_index": qr.metadata.segment_index or 0,
                "start_time": qr.metadata.segment_start or 0.0,
                "end_time": qr.metadata.segment_end or 0.0,
                "similarity_score": qr.similarity_score,
            }
            results_list.append(entry)

        # Build the full result payload
        result_payload: Dict[str, Any] = {
            "job_id": job_id,
            "missionId": mission_id,
            "prompt": prompt,
            "results": results_list,
            "total_results": len(results_list),
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }

        if analysis:
            result_payload["analysis"] = analysis

        # Serialize to JSON
        json_body = json.dumps(result_payload, ensure_ascii=False, indent=2)

        logger.info(
            "Writing results to S3: job_id=%s, key=%s, total_results=%d",
            job_id, s3_key, len(results_list),
        )

        # Upload to S3 via executor (boto3 is synchronous)
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=s3_key,
                Body=json_body.encode("utf-8"),
                ContentType="application/json",
            ),
        )

        logger.info(
            "Results written successfully: job_id=%s, s3_uri=%s",
            job_id, s3_uri,
        )

        return s3_uri

    async def read_result(self, job_id: str) -> Optional[dict]:
        """从 S3 读取结果 JSON

        读取并反序列化 results/{job_id}/result.json。

        Args:
            job_id: 任务唯一标识符

        Returns:
            Optional[dict]: 结果字典，文件不存在时返回 None
        """
        s3_key = f"results/{job_id}/result.json"

        try:
            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None,
                lambda: self.s3_client.get_object(
                    Bucket=self.bucket_name,
                    Key=s3_key,
                ),
            )

            body = response["Body"].read().decode("utf-8")
            result = json.loads(body)

            logger.info(
                "Result read successfully: job_id=%s, key=%s",
                job_id, s3_key,
            )

            return result

        except self.s3_client.exceptions.NoSuchKey:
            logger.warning(
                "Result not found in S3: job_id=%s, key=%s",
                job_id, s3_key,
            )
            return None
        except Exception as e:
            logger.warning(
                "Failed to read result from S3: job_id=%s, error=%s",
                job_id, str(e),
            )
            return None
