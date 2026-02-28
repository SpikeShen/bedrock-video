"""
AWS S3 Vector 后端实现（服务本地副本）

从 src/backends/s3_vector_backend.py 复制，
使 service/ 可以独立部署，无需依赖 src/。
"""

import logging
from typing import List, Optional, Dict

import boto3
import numpy as np

from .vector_store_abc import VectorStore
from .models import ContentType, EmbeddingMetadata, QueryResult
from .exceptions import (
    VectorStoreDimensionError,
    VectorStoreBackendError,
    VectorStoreConnectionError
)

logger = logging.getLogger(__name__)


class S3VectorBackend(VectorStore):
    """AWS S3 Vectors 后端实现

    使用 Amazon S3 Vectors 服务进行向量存储和查询。S3 Vectors 提供
    经过成本优化的向量存储，适用于生产环境的大规模部署。

    Attributes:
        vector_bucket_name: S3 vector bucket 名称
        region: AWS 区域
        index_name: 向量索引名称
        dimension: 向量维度（默认 1024）
        distance_metric: 距离度量（cosine 或 euclidean）
        client: boto3 S3 Vectors 客户端
        metadata_cache: 元数据缓存字典（用于快速查找）
    """

    def __init__(self, vector_bucket_name: str, region: str,
                 index_name: str = "embeddings", dimension: int = 1024,
                 distance_metric: str = "cosine"):
        """初始化 S3 Vector 后端

        Args:
            vector_bucket_name: S3 vector bucket 名称
            region: AWS 区域
            index_name: 向量索引名称，默认 "embeddings"
            dimension: 向量维度，默认 1024
            distance_metric: 距离度量，"cosine" 或 "euclidean"，默认 "cosine"

        Raises:
            VectorStoreConnectionError: 如果无法连接到 S3 Vectors 服务
            VectorStoreBackendError: 如果初始化失败
        """
        self.vector_bucket_name = vector_bucket_name
        self.region = region
        self.index_name = index_name
        self.dimension = dimension
        self.distance_metric = distance_metric

        # 验证距离度量
        if distance_metric not in ['cosine', 'euclidean']:
            raise ValueError(
                f"Invalid distance metric: {distance_metric}. "
                "Must be 'cosine' or 'euclidean'"
            )

        try:
            # 初始化 S3 Vectors 客户端
            self.client = boto3.client('s3vectors', region_name=region)

            # 元数据缓存（用于快速查找）
            self.metadata_cache: Dict[str, EmbeddingMetadata] = {}

            # 确保 vector bucket 和索引存在
            self._ensure_vector_bucket_exists()
            self._ensure_index_exists()

            logger.info(
                f"Initialized S3VectorBackend: bucket={vector_bucket_name}, "
                f"index={index_name}, region={region}, metric={distance_metric}"
            )

        except Exception as e:
            logger.error(f"Failed to initialize S3 Vector backend: {e}", exc_info=True)
            raise VectorStoreConnectionError(
                f"Failed to connect to S3 Vectors service: {str(e)}"
            ) from e

    def _ensure_vector_bucket_exists(self):
        """确保 vector bucket 存在

        Raises:
            VectorStoreBackendError: 如果创建 bucket 失败
        """
        try:
            self.client.get_vector_bucket(vectorBucketName=self.vector_bucket_name)
            logger.debug(f"Vector bucket {self.vector_bucket_name} exists")

        except self.client.exceptions.NotFoundException:
            logger.info(f"Creating vector bucket: {self.vector_bucket_name}")
            try:
                self.client.create_vector_bucket(
                    vectorBucketName=self.vector_bucket_name
                )
                logger.info(f"Created vector bucket: {self.vector_bucket_name}")
            except Exception as e:
                logger.error(f"Failed to create vector bucket: {e}", exc_info=True)
                raise VectorStoreBackendError(
                    f"Failed to create vector bucket {self.vector_bucket_name}: {str(e)}"
                ) from e

        except Exception as e:
            logger.error(f"Failed to check vector bucket: {e}", exc_info=True)
            raise VectorStoreBackendError(
                f"Failed to check vector bucket {self.vector_bucket_name}: {str(e)}"
            ) from e

    def _ensure_index_exists(self):
        """确保向量索引存在

        Raises:
            VectorStoreBackendError: 如果创建索引失败
        """
        try:
            self.client.get_index(
                vectorBucketName=self.vector_bucket_name,
                indexName=self.index_name
            )
            logger.debug(f"Index {self.index_name} exists")

        except self.client.exceptions.NotFoundException:
            logger.info(f"Creating index: {self.index_name}")
            try:
                self.client.create_index(
                    vectorBucketName=self.vector_bucket_name,
                    indexName=self.index_name,
                    dimension=self.dimension,
                    distanceMetric=self.distance_metric,
                    dataType='float32'
                )
                logger.info(
                    f"Created index: {self.index_name} "
                    f"(dimension={self.dimension}, metric={self.distance_metric})"
                )
            except Exception as e:
                logger.error(f"Failed to create index: {e}", exc_info=True)
                raise VectorStoreBackendError(
                    f"Failed to create index {self.index_name}: {str(e)}"
                ) from e

        except Exception as e:
            logger.error(f"Failed to check index: {e}", exc_info=True)
            raise VectorStoreBackendError(
                f"Failed to check index {self.index_name}: {str(e)}"
            ) from e

    def _prepare_metadata_for_s3(self, metadata: EmbeddingMetadata) -> Dict:
        """准备元数据以符合 S3 Vectors 要求

        S3 Vectors 不支持嵌套字典值，需要将 extra 字段展平为顶级字段。

        Args:
            metadata: 原始元数据对象

        Returns:
            Dict: S3 Vectors 兼容的元数据字典
        """
        metadata_dict = {
            'content_type': metadata.content_type.value,
            'source_path': metadata.source_path,
            'timestamp': metadata.timestamp,
            'embedding_id': metadata.embedding_id
        }

        # 添加可选字段
        if metadata.segment_start is not None:
            metadata_dict['segment_start'] = metadata.segment_start
        if metadata.segment_end is not None:
            metadata_dict['segment_end'] = metadata.segment_end
        if metadata.segment_index is not None:
            metadata_dict['segment_index'] = metadata.segment_index
        if metadata.page_number is not None:
            metadata_dict['page_number'] = metadata.page_number
        if metadata.chunk_index is not None:
            metadata_dict['chunk_index'] = metadata.chunk_index

        # 展平 extra 字段到顶级元数据
        if metadata.extra:
            for key, value in metadata.extra.items():
                prefixed_key = f"extra_{key}"

                if isinstance(value, (str, int, float, bool)):
                    metadata_dict[prefixed_key] = value
                elif isinstance(value, (list, tuple)):
                    if all(isinstance(item, (str, int, float, bool)) for item in value):
                        metadata_dict[prefixed_key] = list(value)
                    else:
                        metadata_dict[prefixed_key] = str(value)
                else:
                    metadata_dict[prefixed_key] = str(value)

        return metadata_dict

    def store(self, embedding: np.ndarray, metadata: EmbeddingMetadata) -> str:
        """存储单个嵌入向量到 S3 Vectors

        Args:
            embedding: 1024 维 numpy 数组
            metadata: 关联的元数据

        Returns:
            str: 嵌入向量 ID

        Raises:
            VectorStoreDimensionError: 如果向量维度不是 1024
            VectorStoreBackendError: 如果存储操作失败
        """
        if embedding.shape[0] != self.dimension:
            raise VectorStoreDimensionError(
                f"Expected {self.dimension}D vector, got {embedding.shape[0]}D"
            )

        try:
            metadata_dict = self._prepare_metadata_for_s3(metadata)

            self.client.put_vectors(
                vectorBucketName=self.vector_bucket_name,
                indexName=self.index_name,
                vectors=[{
                    'key': metadata.embedding_id,
                    'data': {'float32': embedding.astype(np.float32).tolist()},
                    'metadata': metadata_dict
                }]
            )

            self.metadata_cache[metadata.embedding_id] = metadata

            logger.debug(f"Stored vector: {metadata.embedding_id}")
            return metadata.embedding_id

        except Exception as e:
            logger.error(f"Failed to store vector: {e}", exc_info=True)
            raise VectorStoreBackendError(
                f"S3 Vectors storage failed: {str(e)}"
            ) from e

    def store_batch(self, embeddings: List[np.ndarray],
                   metadata_list: List[EmbeddingMetadata]) -> List[str]:
        """批量存储嵌入向量到 S3 Vectors

        S3 Vectors 支持每次请求最多 500 个向量。
        此方法会自动将大批次分割为多个子批次。

        Args:
            embeddings: 1024 维 numpy 数组列表
            metadata_list: 元数据对象列表

        Returns:
            List[str]: 嵌入向量 ID 列表

        Raises:
            ValueError: 如果 embeddings 和 metadata_list 长度不匹配
            VectorStoreDimensionError: 如果任何向量维度不是 1024
            VectorStoreBackendError: 如果存储操作失败
        """
        if len(embeddings) != len(metadata_list):
            raise ValueError(
                f"Embeddings and metadata lists must have same length: "
                f"{len(embeddings)} != {len(metadata_list)}"
            )

        # 验证所有向量维度
        for i, emb in enumerate(embeddings):
            if emb.shape[0] != self.dimension:
                raise VectorStoreDimensionError(
                    f"Vector at index {i}: expected {self.dimension}D, "
                    f"got {emb.shape[0]}D"
                )

        batch_size = 500
        embedding_ids = []

        try:
            for i in range(0, len(embeddings), batch_size):
                batch_embeddings = embeddings[i:i + batch_size]
                batch_metadata = metadata_list[i:i + batch_size]

                vectors = []
                for emb, meta in zip(batch_embeddings, batch_metadata):
                    metadata_dict = self._prepare_metadata_for_s3(meta)

                    vectors.append({
                        'key': meta.embedding_id,
                        'data': {'float32': emb.astype(np.float32).tolist()},
                        'metadata': metadata_dict
                    })

                    self.metadata_cache[meta.embedding_id] = meta
                    embedding_ids.append(meta.embedding_id)

                self.client.put_vectors(
                    vectorBucketName=self.vector_bucket_name,
                    indexName=self.index_name,
                    vectors=vectors
                )

                logger.info(f"Stored batch of {len(vectors)} vectors")

            return embedding_ids

        except Exception as e:
            logger.error(f"Failed to store batch: {e}", exc_info=True)
            raise VectorStoreBackendError(
                f"S3 Vectors batch storage failed: {str(e)}"
            ) from e

    def query(self, query_embedding: np.ndarray, top_k: int = 5,
             content_type: Optional[ContentType] = None,
             video_id: Optional[str] = None) -> List[QueryResult]:
        """查询相似嵌入向量

        Args:
            query_embedding: 1024 维查询向量
            top_k: 返回的结果数量，默认 5
            content_type: 可选的内容类型过滤
            video_id: 可选的视频ID过滤

        Returns:
            List[QueryResult]: 按相似度排序的查询结果列表

        Raises:
            VectorStoreDimensionError: 如果查询向量维度不是 1024
            VectorStoreBackendError: 如果查询操作失败
        """
        if query_embedding.shape[0] != self.dimension:
            raise VectorStoreDimensionError(
                f"Expected {self.dimension}D vector, got {query_embedding.shape[0]}D"
            )

        try:
            query_params = {
                'vectorBucketName': self.vector_bucket_name,
                'indexName': self.index_name,
                'queryVector': {'float32': query_embedding.astype(np.float32).tolist()},
                'topK': top_k,
                'returnDistance': True,
                'returnMetadata': True
            }

            filters = {}
            if content_type:
                filters['content_type'] = content_type.value
            if video_id:
                filters['extra_video_id'] = video_id

            if filters:
                query_params['filter'] = filters

            response = self.client.query_vectors(**query_params)

            results = []
            for vector in response.get('vectors', []):
                meta_dict = vector.get('metadata', {})

                # 重构 extra 字段
                extra = {}
                for key, value in meta_dict.items():
                    if key.startswith('extra_'):
                        original_key = key[6:]
                        extra[original_key] = value

                metadata = EmbeddingMetadata(
                    content_type=ContentType(meta_dict['content_type']),
                    source_path=meta_dict['source_path'],
                    timestamp=meta_dict['timestamp'],
                    embedding_id=meta_dict['embedding_id'],
                    segment_start=meta_dict.get('segment_start'),
                    segment_end=meta_dict.get('segment_end'),
                    segment_index=meta_dict.get('segment_index'),
                    page_number=meta_dict.get('page_number'),
                    chunk_index=meta_dict.get('chunk_index'),
                    extra=extra if extra else None
                )

                distance = vector.get('distance', 0)
                if response.get('distanceMetric') == 'cosine':
                    similarity_score = 1.0 - distance
                else:
                    similarity_score = 1.0 / (1.0 + distance)

                results.append(QueryResult(
                    embedding_id=vector['key'],
                    similarity_score=float(similarity_score),
                    metadata=metadata
                ))

            logger.debug(f"Query returned {len(results)} results")
            return results

        except Exception as e:
            logger.error(f"Failed to query vectors: {e}", exc_info=True)
            raise VectorStoreBackendError(
                f"S3 Vectors query failed: {str(e)}"
            ) from e

    def delete(self, embedding_id: str) -> bool:
        """删除嵌入向量

        Args:
            embedding_id: 要删除的嵌入向量 ID

        Returns:
            bool: 如果成功删除返回 True，如果未找到返回 False

        Raises:
            VectorStoreBackendError: 如果删除操作失败
        """
        try:
            self.client.delete_vectors(
                vectorBucketName=self.vector_bucket_name,
                indexName=self.index_name,
                keys=[embedding_id]
            )

            self.metadata_cache.pop(embedding_id, None)

            logger.debug(f"Deleted vector: {embedding_id}")
            return True

        except self.client.exceptions.NotFoundException:
            logger.warning(f"Vector not found: {embedding_id}")
            return False
        except Exception as e:
            logger.error(f"Failed to delete vector: {e}", exc_info=True)
            raise VectorStoreBackendError(
                f"S3 Vectors delete failed: {str(e)}"
            ) from e

    def update_metadata(self, embedding_id: str,
                       metadata: EmbeddingMetadata) -> bool:
        """更新嵌入向量元数据

        注意：S3 Vectors 不支持直接更新元数据。

        Args:
            embedding_id: 要更新的嵌入向量 ID
            metadata: 新的元数据

        Returns:
            bool: 如果成功更新返回 True，如果未找到返回 False

        Raises:
            VectorStoreBackendError: 如果更新操作失败
        """
        try:
            if not self.exists(embedding_id):
                return False

            logger.warning(
                f"S3 Vectors does not support metadata updates without vector data. "
                f"Cannot update metadata for {embedding_id}"
            )
            return False

        except Exception as e:
            logger.error(f"Failed to update metadata: {e}", exc_info=True)
            raise VectorStoreBackendError(
                f"S3 Vectors metadata update failed: {str(e)}"
            ) from e

    def exists(self, embedding_id: str) -> bool:
        """检查嵌入向量是否存在

        Args:
            embedding_id: 要检查的嵌入向量 ID

        Returns:
            bool: 如果存在返回 True，否则返回 False
        """
        try:
            response = self.client.get_vectors(
                vectorBucketName=self.vector_bucket_name,
                indexName=self.index_name,
                keys=[embedding_id]
            )
            return len(response.get('vectors', [])) > 0
        except self.client.exceptions.NotFoundException:
            return False
        except Exception as e:
            logger.error(f"Failed to check existence: {e}", exc_info=True)
            return False

    def list_embeddings(self, content_type: Optional[ContentType] = None,
                       limit: int = 100, offset: int = 0) -> List[EmbeddingMetadata]:
        """列出存储的嵌入向量元数据

        Args:
            content_type: 可选的内容类型过滤
            limit: 返回的最大结果数，默认 100
            offset: 分页偏移量，默认 0

        Returns:
            List[EmbeddingMetadata]: 元数据对象列表

        Raises:
            VectorStoreBackendError: 如果列表操作失败
        """
        try:
            params = {
                'vectorBucketName': self.vector_bucket_name,
                'indexName': self.index_name,
                'maxResults': limit
            }

            response = self.client.list_vectors(**params)

            keys = [v['key'] for v in response.get('vectors', [])]
            if not keys:
                return []

            get_response = self.client.get_vectors(
                vectorBucketName=self.vector_bucket_name,
                indexName=self.index_name,
                keys=keys,
                returnMetadata=True
            )

            results = []
            for vector in get_response.get('vectors', []):
                meta_dict = vector.get('metadata', {})

                if not meta_dict or 'content_type' not in meta_dict:
                    logger.warning(f"Skipping vector {vector.get('key')} without proper metadata")
                    continue

                if content_type and meta_dict.get('content_type') != content_type.value:
                    continue

                try:
                    extra = {}
                    for key, value in meta_dict.items():
                        if key.startswith('extra_'):
                            original_key = key[6:]
                            extra[original_key] = value

                    metadata = EmbeddingMetadata(
                        content_type=ContentType(meta_dict['content_type']),
                        source_path=meta_dict.get('source_path', ''),
                        timestamp=meta_dict.get('timestamp', 0.0),
                        embedding_id=meta_dict.get('embedding_id', vector.get('key', '')),
                        segment_start=meta_dict.get('segment_start'),
                        segment_end=meta_dict.get('segment_end'),
                        segment_index=meta_dict.get('segment_index'),
                        page_number=meta_dict.get('page_number'),
                        chunk_index=meta_dict.get('chunk_index'),
                        extra=extra if extra else None
                    )
                    results.append(metadata)
                except (KeyError, ValueError) as e:
                    logger.warning(f"Failed to parse metadata for vector {vector.get('key')}: {e}")
                    continue

            return results[offset:offset + limit]

        except Exception as e:
            logger.error(f"Failed to list embeddings: {e}", exc_info=True)
            raise VectorStoreBackendError(
                f"S3 Vectors list failed: {str(e)}"
            ) from e

    def get_stats(self) -> Dict:
        """获取存储统计信息

        Returns:
            Dict: 包含统计信息的字典

        Raises:
            VectorStoreBackendError: 如果统计操作失败
        """
        try:
            index_info = self.client.get_index(
                vectorBucketName=self.vector_bucket_name,
                indexName=self.index_name
            )

            list_response = self.client.list_vectors(
                vectorBucketName=self.vector_bucket_name,
                indexName=self.index_name,
                maxResults=1000
            )

            vectors = list_response.get('vectors', [])
            total_count = len(vectors)

            video_count = 0
            document_count = 0
            image_count = 0

            if vectors:
                keys = [v['key'] for v in vectors]
                try:
                    get_response = self.client.get_vectors(
                        vectorBucketName=self.vector_bucket_name,
                        indexName=self.index_name,
                        keys=keys,
                        returnMetadata=True
                    )

                    for vector in get_response.get('vectors', []):
                        meta_dict = vector.get('metadata', {})
                        ct = meta_dict.get('content_type')

                        if ct == ContentType.VIDEO.value:
                            video_count += 1
                        elif ct == ContentType.DOCUMENT.value:
                            document_count += 1
                        elif ct == ContentType.IMAGE.value:
                            image_count += 1

                except Exception as e:
                    logger.warning(f"Failed to get detailed metadata for stats: {e}")
                    if self.metadata_cache:
                        for meta in self.metadata_cache.values():
                            if meta.content_type == ContentType.VIDEO:
                                video_count += 1
                            elif meta.content_type == ContentType.DOCUMENT:
                                document_count += 1
                            elif meta.content_type == ContentType.IMAGE:
                                image_count += 1

            return {
                'backend_type': 's3_vector',
                'total_count': total_count,
                'video_count': video_count,
                'document_count': document_count,
                'image_count': image_count,
                'dimension': index_info.get('dimension', self.dimension),
                'distance_metric': index_info.get('distanceMetric', self.distance_metric),
                'vector_bucket': self.vector_bucket_name,
                'index_name': self.index_name,
                'region': self.region
            }

        except Exception as e:
            logger.error(f"Failed to get stats: {e}", exc_info=True)
            return {
                'backend_type': 's3_vector',
                'total_count': 0,
                'video_count': 0,
                'document_count': 0,
                'image_count': 0,
                'error': str(e)
            }
