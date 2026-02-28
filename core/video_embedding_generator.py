"""
嵌入向量生成器模块（服务本地副本）

从 src/video_embedding_generator.py 复制，
使 service/ 可以独立部署，无需依赖 src/。
"""

import logging
import boto3
import json
import time
import numpy as np
from botocore.exceptions import (
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
    ProfileNotFound,
    BotoCoreError,
    ReadTimeoutError,
    ConnectTimeoutError
)
from typing import Optional, List, Callable, Any, TYPE_CHECKING

from .config import AWSConfig, EmbeddingConfig
from .exceptions import BedrockAPIError, ConfigurationError
from .models import VideoSegment

# 使用 TYPE_CHECKING 避免循环导入
if TYPE_CHECKING:
    from .vector_store_abc import VectorStore

logger = logging.getLogger(__name__)


class VideoEmbeddingGenerator:
    """
    视频嵌入向量生成器

    负责调用 AWS Bedrock Nova MME 模型生成视频片段和文本查询的嵌入向量。
    """

    def __init__(
        self,
        aws_config: Optional[AWSConfig] = None,
        embedding_config: Optional[EmbeddingConfig] = None,
        vector_store: Optional['VectorStore'] = None
    ):
        """
        初始化嵌入生成器

        参数:
            aws_config: AWS 配置对象，如果为 None 则从环境变量读取
            embedding_config: 嵌入配置对象，如果为 None 则使用默认配置
            vector_store: 可选的向量存储实例
        """
        self.aws_config = aws_config or AWSConfig.from_env()
        self.embedding_config = embedding_config or EmbeddingConfig()
        self.vector_store = vector_store

        # 初始化 boto3 客户端
        self.bedrock_runtime_client = None
        self.s3_client = None
        self._initialize_bedrock_client()
        self._initialize_s3_client()

        logger.info(
            f"EmbeddingGenerator initialized with region={self.aws_config.region_name}, "
            f"model={self.embedding_config.model_id}, "
            f"dimension={self.embedding_config.embedding_dim}, "
            f"s3_bucket={self.aws_config.s3_bucket}, "
            f"vector_store={'provided' if vector_store else 'not provided'}"
        )

    def _initialize_bedrock_client(self) -> None:
        """
        初始化 AWS Bedrock Runtime 客户端

        异常:
            ConfigurationError: 凭证配置无效或缺失
            BedrockAPIError: 客户端初始化失败
        """
        try:
            client_kwargs = {
                "service_name": "bedrock-runtime",
                "region_name": self.aws_config.region_name
            }

            if self.aws_config.access_key_id and self.aws_config.secret_access_key:
                logger.debug("Using explicit AWS credentials")
                client_kwargs["aws_access_key_id"] = self.aws_config.access_key_id
                client_kwargs["aws_secret_access_key"] = self.aws_config.secret_access_key

            elif self.aws_config.profile_name:
                logger.debug(f"Using AWS profile: {self.aws_config.profile_name}")
                session = boto3.Session(profile_name=self.aws_config.profile_name)
                self.bedrock_runtime_client = session.client(**client_kwargs)
                self._validate_credentials()
                return

            else:
                logger.debug("Using default AWS credentials chain")

            self.bedrock_runtime_client = boto3.client(**client_kwargs)
            self._validate_credentials()

        except NoCredentialsError as e:
            error_msg = (
                "AWS credentials not found. Please configure credentials using one of:\n"
                "1. Environment variables: AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY\n"
                "2. AWS CLI configuration file (~/.aws/credentials)\n"
                "3. IAM role (for EC2 instances)"
            )
            logger.error(error_msg)
            raise ConfigurationError(error_msg) from e

        except PartialCredentialsError as e:
            error_msg = (
                "Incomplete AWS credentials. Both AWS_ACCESS_KEY_ID and "
                "AWS_SECRET_ACCESS_KEY must be provided."
            )
            logger.error(error_msg)
            raise ConfigurationError(error_msg) from e

        except ProfileNotFound as e:
            error_msg = f"AWS profile '{self.aws_config.profile_name}' not found in credentials file"
            logger.error(error_msg)
            raise ConfigurationError(error_msg) from e

        except ConfigurationError:
            raise

        except BotoCoreError as e:
            error_msg = f"Failed to initialize AWS Bedrock client: {str(e)}"
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from e

        except Exception as e:
            error_msg = f"Unexpected error initializing Bedrock client: {str(e)}"
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from e

    def _validate_credentials(self) -> None:
        """
        验证 AWS 凭证是否有效

        异常:
            ConfigurationError: 凭证无效或认证失败
            BedrockAPIError: 区域不支持或其他 API 错误
        """
        try:
            # 使用与 bedrock client 相同的凭证链创建 STS client
            sts_kwargs = {
                "service_name": "sts",
                "region_name": self.aws_config.region_name,
            }

            if self.aws_config.access_key_id and self.aws_config.secret_access_key:
                sts_kwargs["aws_access_key_id"] = self.aws_config.access_key_id
                sts_kwargs["aws_secret_access_key"] = self.aws_config.secret_access_key
                sts_client = boto3.client(**sts_kwargs)
            elif self.aws_config.profile_name:
                session = boto3.Session(profile_name=self.aws_config.profile_name)
                sts_client = session.client(**sts_kwargs)
            else:
                sts_client = boto3.client(**sts_kwargs)

            response = sts_client.get_caller_identity()
            logger.info(f"AWS credentials validated for account: {response.get('Account')}")

            self._validate_region()

        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            error_message = e.response.get("Error", {}).get("Message", "")

            if error_code in ["InvalidClientTokenId", "SignatureDoesNotMatch", "UnrecognizedClientException"]:
                error_msg = f"Invalid AWS credentials: {error_message}"
                logger.error(error_msg)
                raise ConfigurationError(error_msg) from e

            error_msg = f"AWS credential validation failed: {error_message}"
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from e

        except Exception as e:
            error_msg = f"Unexpected error validating credentials: {str(e)}"
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from e

    def _validate_region(self) -> None:
        """
        验证配置的 AWS 区域是否支持 Bedrock 服务
        """
        supported_regions = [
            "us-east-1",
            "us-west-2",
            "eu-west-1",
            "eu-central-1",
            "ap-southeast-1",
            "ap-northeast-1"
        ]

        if self.aws_config.region_name not in supported_regions:
            error_msg = (
                f"Region '{self.aws_config.region_name}' may not support Amazon Nova MME model. "
                f"Supported regions: {', '.join(supported_regions)}. "
                f"Please verify the region or update the supported regions list."
            )
            logger.warning(error_msg)

    def _initialize_s3_client(self) -> None:
        """
        初始化 AWS S3 客户端
        """
        try:
            client_kwargs = {
                "service_name": "s3",
                "region_name": self.aws_config.region_name
            }

            if self.aws_config.access_key_id and self.aws_config.secret_access_key:
                logger.debug("Using explicit AWS credentials for S3")
                client_kwargs["aws_access_key_id"] = self.aws_config.access_key_id
                client_kwargs["aws_secret_access_key"] = self.aws_config.secret_access_key

            elif self.aws_config.profile_name:
                logger.debug(f"Using AWS profile for S3: {self.aws_config.profile_name}")
                session = boto3.Session(profile_name=self.aws_config.profile_name)
                self.s3_client = session.client(**client_kwargs)
                logger.info("S3 client initialized successfully")
                return

            else:
                logger.debug("Using default AWS credentials chain for S3")

            self.s3_client = boto3.client(**client_kwargs)
            logger.info("S3 client initialized successfully")

        except Exception as e:
            error_msg = f"Failed to initialize S3 client: {str(e)}"
            logger.warning(error_msg)
            self.s3_client = None

    def _upload_segment_to_s3(self, video_segment: VideoSegment) -> str:
        """
        上传视频片段到 S3 并返回 URI

        参数:
            video_segment: 视频片段对象

        返回:
            str: S3 URI

        异常:
            ConfigurationError: S3 未配置
            BedrockAPIError: S3 上传失败
        """
        if not self.aws_config.s3_bucket:
            error_msg = (
                "S3 bucket not configured. Please set AWS_S3_VIDEOS_BUCKET environment variable "
                "or provide s3_bucket in AWSConfig. Video embeddings require S3 storage."
            )
            logger.error(error_msg)
            raise ConfigurationError(error_msg)

        if self.s3_client is None:
            error_msg = "S3 client not initialized"
            logger.error(error_msg)
            raise BedrockAPIError(error_msg)

        if video_segment.frame_data is None:
            error_msg = f"No video data to upload for segment {video_segment.segment_id}"
            logger.error(error_msg)
            raise ValueError(error_msg)

        try:
            s3_key = f"{self.aws_config.s3_prefix}/{video_segment.segment_id}.mp4"

            logger.debug(f"Uploading segment {video_segment.segment_id} to S3: s3://{self.aws_config.s3_bucket}/{s3_key}")
            self.s3_client.put_object(
                Bucket=self.aws_config.s3_bucket,
                Key=s3_key,
                Body=video_segment.frame_data,
                ContentType="video/mp4"
            )

            s3_uri = f"s3://{self.aws_config.s3_bucket}/{s3_key}"
            logger.info(f"Successfully uploaded segment {video_segment.segment_id} to {s3_uri}")

            return s3_uri

        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            error_message = e.response.get("Error", {}).get("Message", "")
            error_msg = f"S3 upload failed for segment {video_segment.segment_id}: {error_code} - {error_message}"
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from e

        except Exception as e:
            error_msg = f"Unexpected error uploading segment {video_segment.segment_id} to S3: {str(e)}"
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from e

    def _is_retryable_error(self, error: Exception) -> bool:
        """
        判断错误是否可重试

        参数:
            error: 异常对象

        返回:
            bool: 是否可重试
        """
        # 超时错误总是可重试
        if isinstance(error, (ReadTimeoutError, ConnectTimeoutError)):
            logger.debug(f"Timeout error detected: {type(error).__name__}")
            return True

        # 检查 ClientError
        if isinstance(error, ClientError):
            error_code = error.response.get("Error", {}).get("Code", "")
            status_code = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)

            retryable_codes = [
                "ThrottlingException",
                "TooManyRequestsException",
                "ServiceUnavailableException",
                "InternalServerException",
                "RequestTimeout",
                "RequestTimeoutException"
            ]

            if error_code in retryable_codes:
                logger.debug(f"Retryable error code detected: {error_code}")
                return True

            if 500 <= status_code < 600:
                logger.debug(f"Server error status code detected: {status_code}")
                return True

            non_retryable_codes = [
                "UnauthorizedException",
                "InvalidSignatureException",
                "SignatureDoesNotMatch",
                "InvalidClientTokenId",
                "ValidationException",
                "InvalidParameterException",
                "ServiceQuotaExceededException",
                "ResourceNotFoundException",
                "AccessDeniedException"
            ]

            if error_code in non_retryable_codes:
                logger.debug(f"Non-retryable error code detected: {error_code}")
                return False

        return False

    def _retry_with_exponential_backoff(
        self,
        func: Callable[[], Any],
        operation_name: str,
        context: str = ""
    ) -> Any:
        """
        使用指数退避策略重试函数调用

        参数:
            func: 要执行的函数（无参数）
            operation_name: 操作名称（用于日志）
            context: 上下文信息（用于日志）

        返回:
            Any: 函数执行结果

        异常:
            BedrockAPIError: 所有重试失败后抛出
        """
        max_retries = self.embedding_config.max_retries
        base_delay = self.embedding_config.retry_delay

        last_error = None

        for attempt in range(max_retries + 1):
            try:
                result = func()

                if attempt > 0:
                    logger.info(
                        f"{operation_name} succeeded after {attempt} retry(ies) {context}"
                    )

                return result

            except Exception as e:
                last_error = e

                is_retryable = self._is_retryable_error(e)

                if not is_retryable:
                    logger.error(
                        f"{operation_name} failed with non-retryable error {context}: "
                        f"{type(e).__name__} - {str(e)}"
                    )
                    raise

                if attempt >= max_retries:
                    logger.error(
                        f"{operation_name} failed after {max_retries} retries {context}: "
                        f"{type(e).__name__} - {str(e)}"
                    )
                    break

                delay = base_delay * (2 ** attempt)

                logger.warning(
                    f"{operation_name} failed (attempt {attempt + 1}/{max_retries + 1}) {context}: "
                    f"{type(e).__name__} - {str(e)}. "
                    f"Retrying in {delay:.1f}s..."
                )

                time.sleep(delay)

        error_msg = (
            f"{operation_name} failed after {max_retries} retries {context}: "
            f"{type(last_error).__name__} - {str(last_error)}"
        )

        if isinstance(last_error, (ReadTimeoutError, ConnectTimeoutError)):
            error_msg = (
                f"{operation_name} timeout after {max_retries} retries {context}. "
                f"The API request exceeded the timeout limit. Please try again later."
            )
        elif isinstance(last_error, ClientError):
            error_code = last_error.response.get("Error", {}).get("Code", "")
            if "Timeout" in error_code or "timeout" in error_code.lower():
                error_msg = (
                    f"{operation_name} timeout after {max_retries} retries {context}: "
                    f"{error_code}. Please try again later."
                )

        logger.error(error_msg)
        raise BedrockAPIError(error_msg) from last_error

    def get_client(self):
        """
        获取 Bedrock Runtime 客户端实例

        返回:
            boto3.client: Bedrock Runtime 客户端
        """
        if self.bedrock_runtime_client is None:
            error_msg = "Bedrock client not initialized"
            logger.error(error_msg)
            raise BedrockAPIError(error_msg)

        return self.bedrock_runtime_client

    def generate_video_embedding(self, video_segment: VideoSegment) -> np.ndarray:
        """
        为视频片段生成嵌入向量

        参数:
            video_segment: 视频片段对象

        返回:
            np.ndarray: 嵌入向量

        异常:
            BedrockAPIError: API 调用失败
            ValueError: 视频片段数据无效
        """
        if video_segment.frame_data is None and video_segment.s3_uri is None:
            error_msg = (
                f"Invalid video segment {video_segment.segment_id}: "
                "neither frame_data nor s3_uri is provided"
            )
            logger.error(error_msg)
            raise ValueError(error_msg)

        duration = video_segment.end_time - video_segment.start_time
        use_async = duration > self.embedding_config.async_threshold

        try:
            if use_async:
                logger.info(
                    f"Using async API for video segment {video_segment.segment_id} "
                    f"(duration: {duration:.2f}s)"
                )
                return self._generate_video_embedding_async(video_segment)
            else:
                logger.debug(
                    f"Using sync API for video segment {video_segment.segment_id} "
                    f"(duration: {duration:.2f}s)"
                )
                return self._generate_video_embedding_sync(video_segment)

        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            error_message = e.response.get("Error", {}).get("Message", "")
            error_msg = (
                f"Bedrock API error for segment {video_segment.segment_id}: "
                f"{error_code} - {error_message}"
            )
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from e

        except Exception as e:
            error_msg = (
                f"Unexpected error generating embedding for segment "
                f"{video_segment.segment_id}: {str(e)}"
            )
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from e

    def _generate_video_embedding_sync(self, video_segment: VideoSegment) -> np.ndarray:
        """
        使用同步 API 生成视频嵌入向量

        参数:
            video_segment: 视频片段对象

        返回:
            np.ndarray: 嵌入向量
        """
        def _call_api() -> np.ndarray:
            """内部函数：执行实际的 API 调用"""
            request_body = {
                "taskType": "SINGLE_EMBEDDING",
                "singleEmbeddingParams": {
                    "embeddingPurpose": "VIDEO_RETRIEVAL",
                    "embeddingDimension": self.embedding_config.embedding_dim,
                    "video": {
                        "format": "mp4",
                        "embeddingMode": self.embedding_config.embedding_mode
                    }
                }
            }

            # Nova 嵌入 API 不支持内联视频字节，必须使用 S3 URI
            if video_segment.s3_uri:
                s3_uri = video_segment.s3_uri
                logger.debug(f"Using existing S3 URI for segment {video_segment.segment_id}: {s3_uri}")
            else:
                s3_uri = self._upload_segment_to_s3(video_segment)

            request_body["singleEmbeddingParams"]["video"]["source"] = {
                "s3Location": {
                    "uri": s3_uri
                }
            }

            logger.debug(f"Calling invoke_model for segment {video_segment.segment_id}")
            response = self.bedrock_runtime_client.invoke_model(
                modelId=self.embedding_config.model_id,
                contentType="application/json",
                accept="application/json",
                body=json.dumps(request_body)
            )

            response_body = json.loads(response['body'].read())

            # 提取嵌入向量 - 支持两种响应格式
            embeddings = response_body.get("embeddings", [])

            if not embeddings and "embedding" in response_body:
                embedding = response_body.get("embedding")
                if embedding:
                    embedding_array = np.array(embedding, dtype=np.float32)
                    logger.info(
                        f"Generated embedding for segment {video_segment.segment_id}: "
                        f"shape={embedding_array.shape}"
                    )
                    return embedding_array

            if not embeddings:
                error_msg = f"No embeddings found in response for segment {video_segment.segment_id}"
                logger.error(error_msg)
                raise BedrockAPIError(error_msg)

            if self.embedding_config.embedding_mode == "AUDIO_VIDEO_COMBINED":
                combined_emb = None
                for emb_obj in embeddings:
                    if isinstance(emb_obj, dict):
                        if emb_obj.get("embeddingType") == "AUDIO_VIDEO_COMBINED":
                            combined_emb = emb_obj.get("embedding")
                            break
                    else:
                        combined_emb = emb_obj
                        break

                if combined_emb is None:
                    error_msg = f"No AUDIO_VIDEO_COMBINED embedding found in response for segment {video_segment.segment_id}"
                    logger.error(error_msg)
                    raise BedrockAPIError(error_msg)

                embedding = combined_emb
            else:
                audio_embedding = None
                video_embedding = None

                for emb_obj in embeddings:
                    if isinstance(emb_obj, dict):
                        emb_type = emb_obj.get("embeddingType")
                        if emb_type == "AUDIO":
                            audio_embedding = emb_obj.get("embedding")
                        elif emb_type == "VIDEO":
                            video_embedding = emb_obj.get("embedding")

                if audio_embedding is None or video_embedding is None:
                    error_msg = (
                        f"Missing audio or video embedding in response for segment "
                        f"{video_segment.segment_id}"
                    )
                    logger.error(error_msg)
                    raise BedrockAPIError(error_msg)

                embedding = audio_embedding + video_embedding

            embedding_array = np.array(embedding, dtype=np.float32)

            logger.info(
                f"Generated embedding for segment {video_segment.segment_id}: "
                f"shape={embedding_array.shape}"
            )

            return embedding_array

        return self._retry_with_exponential_backoff(
            func=_call_api,
            operation_name="Video embedding generation",
            context=f"for segment {video_segment.segment_id}"
        )

    def _generate_video_embedding_async(self, video_segment: VideoSegment) -> np.ndarray:
        """
        使用异步 API 生成视频嵌入向量

        参数:
            video_segment: 视频片段对象

        返回:
            np.ndarray: 嵌入向量
        """
        logger.warning(
            f"Async API not fully implemented for segment {video_segment.segment_id}, "
            "falling back to sync API"
        )
        return self._generate_video_embedding_sync(video_segment)

    def generate_text_embedding(self, text: str) -> np.ndarray:
        """
        为文本查询生成嵌入向量

        参数:
            text: 查询文本

        返回:
            np.ndarray: 嵌入向量

        异常:
            BedrockAPIError: API 调用失败
            ValueError: 文本为空
        """
        if not text or not text.strip():
            error_msg = "Text query cannot be empty"
            logger.error(error_msg)
            raise ValueError(error_msg)

        text_stripped = text.strip()

        def _call_api() -> np.ndarray:
            """内部函数：执行实际的 API 调用"""
            request_body = {
                "taskType": "SINGLE_EMBEDDING",
                "singleEmbeddingParams": {
                    "embeddingPurpose": "TEXT_RETRIEVAL",
                    "embeddingDimension": self.embedding_config.embedding_dim,
                    "text": {
                        "value": text_stripped,
                        "truncationMode": "END"
                    }
                }
            }

            logger.debug(f"Calling invoke_model for text query: {text_stripped[:50]}...")
            response = self.bedrock_runtime_client.invoke_model(
                modelId=self.embedding_config.model_id,
                contentType="application/json",
                accept="application/json",
                body=json.dumps(request_body)
            )

            response_body = json.loads(response['body'].read())

            embeddings = response_body.get("embeddings", [])

            if not embeddings and "embedding" in response_body:
                embedding = response_body.get("embedding")
                if embedding:
                    embedding_array = np.array(embedding, dtype=np.float32)
                    logger.info(
                        f"Generated text embedding: shape={embedding_array.shape}"
                    )
                    return embedding_array

            if not embeddings:
                error_msg = "No embeddings found in response for text query"
                logger.error(error_msg)
                raise BedrockAPIError(error_msg)

            first_embedding = embeddings[0]
            if isinstance(first_embedding, dict):
                embedding = first_embedding.get("embedding")
            else:
                embedding = first_embedding

            if embedding is None:
                error_msg = "No embedding data found in response for text query"
                logger.error(error_msg)
                raise BedrockAPIError(error_msg)

            embedding_array = np.array(embedding, dtype=np.float32)

            logger.info(
                f"Generated text embedding: shape={embedding_array.shape}"
            )

            return embedding_array

        try:
            return self._retry_with_exponential_backoff(
                func=_call_api,
                operation_name="Text embedding generation",
                context=f"for query: {text_stripped[:50]}..."
            )
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            error_message = e.response.get("Error", {}).get("Message", "")
            error_msg = f"Bedrock API error for text query: {error_code} - {error_message}"
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from e
        except Exception as e:
            error_msg = f"Unexpected error generating text embedding: {str(e)}"
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from e

    def generate_batch_embeddings(
        self,
        video_segments: List[VideoSegment]
    ) -> List[np.ndarray]:
        """
        批量生成嵌入向量

        参数:
            video_segments: 视频片段列表

        返回:
            List[np.ndarray]: 嵌入向量列表

        异常:
            BedrockAPIError: API 调用失败
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        if not video_segments:
            logger.warning("Empty video segments list provided to generate_batch_embeddings")
            return []

        logger.info(
            f"Generating embeddings for {len(video_segments)} video segments "
            f"with max {self.embedding_config.max_concurrent_calls} concurrent calls"
        )

        embeddings_dict = {}
        errors = []

        max_workers = min(
            self.embedding_config.max_concurrent_calls,
            len(video_segments)
        )

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_index = {
                executor.submit(self.generate_video_embedding, segment): i
                for i, segment in enumerate(video_segments)
            }

            completed_count = 0
            for future in as_completed(future_to_index):
                index = future_to_index[future]
                segment = video_segments[index]

                try:
                    embedding = future.result()
                    embeddings_dict[index] = embedding
                    completed_count += 1
                    logger.debug(
                        f"Generated embedding {completed_count}/{len(video_segments)} "
                        f"for segment {segment.segment_id}"
                    )
                except Exception as e:
                    error_msg = f"Failed to generate embedding for segment {segment.segment_id}: {e}"
                    logger.error(error_msg)
                    errors.append((index, segment.segment_id, e))

        if errors:
            first_error = errors[0]
            error_msg = (
                f"Failed to generate embeddings for {len(errors)} segment(s). "
                f"First error at segment {first_error[1]}: {first_error[2]}"
            )
            logger.error(error_msg)
            raise BedrockAPIError(error_msg) from first_error[2]

        embeddings = [embeddings_dict[i] for i in range(len(video_segments))]

        logger.info(f"Successfully generated {len(embeddings)} embeddings using concurrent processing")
        return embeddings
