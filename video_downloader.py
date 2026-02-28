"""
视频下载器

从外部 OSS URL 下载视频文件到本地临时目录，支持重试和指数退避。
"""

import asyncio
import logging
import os
from typing import List
from urllib.parse import urlparse, unquote

import httpx

from .exceptions import DownloadError
from .models import DownloadResult

logger = logging.getLogger(__name__)

# Retry configuration
MAX_RETRIES = 3
BASE_DELAY = 1.0
BACKOFF_FACTOR = 2.0

# HTTP client defaults
DOWNLOAD_TIMEOUT = 120.0  # seconds


class VideoDownloader:
    """视频下载器

    从阿里云 OSS 等外部 URL 下载视频文件到本地临时目录。
    支持并发下载、自动重试和指数退避。

    Attributes:
        max_retries: 最大重试次数（默认 3）
        base_delay: 重试基础延迟秒数（默认 1.0）
        backoff_factor: 指数退避因子（默认 2.0）
        timeout: HTTP 请求超时秒数（默认 120）
    """

    def __init__(
        self,
        max_retries: int = MAX_RETRIES,
        base_delay: float = BASE_DELAY,
        backoff_factor: float = BACKOFF_FACTOR,
        timeout: float = DOWNLOAD_TIMEOUT,
    ):
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.backoff_factor = backoff_factor
        self.timeout = timeout

    async def download_videos(
        self, urls: List[str], temp_dir: str
    ) -> List[DownloadResult]:
        """并发下载视频文件

        从 URL 列表下载视频到指定临时目录。每个 URL 独立重试，
        单个 URL 失败不影响其他 URL 的下载。

        Args:
            urls: 视频 URL 列表
            temp_dir: 本地临时目录路径

        Returns:
            List[DownloadResult]: 每个 URL 的下载结果列表，
                成功的包含 local_path，失败的包含 error 信息
        """
        results: List[DownloadResult] = []

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for url in urls:
                filename = self._extract_filename(url)
                dest_path = os.path.join(temp_dir, filename)
                result = await self._download_single(client, url, dest_path)
                results.append(result)

        return results

    async def _download_single(
        self,
        client: httpx.AsyncClient,
        url: str,
        dest_path: str,
    ) -> DownloadResult:
        """下载单个视频文件，含重试逻辑

        对 HTTP 错误、超时和网络错误进行最多 max_retries 次重试，
        使用指数退避策略。

        Args:
            client: httpx 异步客户端
            url: 视频 URL
            dest_path: 本地目标文件路径

        Returns:
            DownloadResult: 下载结果
        """
        last_error: str = ""

        for attempt in range(1, self.max_retries + 1):
            try:
                logger.info(
                    "Downloading video: url=%s, attempt=%d/%d",
                    url, attempt, self.max_retries,
                )

                response = await client.get(url)
                response.raise_for_status()

                # Write content to file
                with open(dest_path, "wb") as f:
                    f.write(response.content)

                logger.info(
                    "Download succeeded: url=%s, path=%s, size=%d bytes",
                    url, dest_path, len(response.content),
                )

                return DownloadResult(
                    url=url,
                    local_path=dest_path,
                    success=True,
                )

            except httpx.HTTPStatusError as e:
                last_error = f"HTTP {e.response.status_code}: {str(e)}"
                logger.warning(
                    "HTTP error downloading %s (attempt %d/%d): %s",
                    url, attempt, self.max_retries, last_error,
                )

            except httpx.TimeoutException as e:
                last_error = f"Timeout: {str(e)}"
                logger.warning(
                    "Timeout downloading %s (attempt %d/%d): %s",
                    url, attempt, self.max_retries, last_error,
                )

            except (httpx.ConnectError, httpx.NetworkError) as e:
                last_error = f"Network error: {str(e)}"
                logger.warning(
                    "Network error downloading %s (attempt %d/%d): %s",
                    url, attempt, self.max_retries, last_error,
                )

            except Exception as e:
                last_error = f"Unexpected error: {str(e)}"
                logger.warning(
                    "Unexpected error downloading %s (attempt %d/%d): %s",
                    url, attempt, self.max_retries, last_error,
                )

            # Exponential backoff before next retry (skip after last attempt)
            if attempt < self.max_retries:
                delay = self.base_delay * (self.backoff_factor ** (attempt - 1))
                logger.debug(
                    "Retrying in %.1f seconds: url=%s", delay, url,
                )
                await asyncio.sleep(delay)

        # All retries exhausted
        logger.error(
            "Download failed after %d retries: url=%s, error=%s",
            self.max_retries, url, last_error,
        )

        return DownloadResult(
            url=url,
            local_path=None,
            success=False,
            error=last_error,
        )

    @staticmethod
    def _extract_filename(url: str) -> str:
        """从 URL 中提取文件名

        解析 URL 路径部分，提取最后一段作为文件名。
        如果无法提取有效文件名，使用 URL 的哈希值生成。

        Args:
            url: 视频 URL

        Returns:
            str: 文件名
        """
        parsed = urlparse(url)
        path = unquote(parsed.path)
        filename = os.path.basename(path)

        if not filename:
            # Fallback: use hash of URL
            filename = f"video_{hash(url) & 0xFFFFFFFF:08x}.mp4"

        return filename
