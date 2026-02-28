"""
向量存储抽象基类（服务本地副本）

从 src/vector_store_abc.py 复制，
使 service/ 可以独立部署，无需依赖 src/。
"""

from abc import ABC, abstractmethod
from typing import List, Dict, Optional
import numpy as np

from .models import ContentType, EmbeddingMetadata, QueryResult


class VectorStore(ABC):
    """向量存储抽象基类

    定义所有向量存储后端必须实现的接口。所有方法都是抽象的，
    必须由具体的后端实现类提供实现。
    """

    @abstractmethod
    def store(self, embedding: np.ndarray, metadata: EmbeddingMetadata) -> str:
        """存储单个嵌入向量"""
        pass

    @abstractmethod
    def store_batch(self, embeddings: List[np.ndarray],
                   metadata_list: List[EmbeddingMetadata]) -> List[str]:
        """批量存储嵌入向量"""
        pass

    @abstractmethod
    def query(self, query_embedding: np.ndarray, top_k: int = 5,
             content_type: Optional[ContentType] = None,
             video_id: Optional[str] = None) -> List[QueryResult]:
        """查询相似嵌入向量"""
        pass

    @abstractmethod
    def delete(self, embedding_id: str) -> bool:
        """删除嵌入向量"""
        pass

    @abstractmethod
    def update_metadata(self, embedding_id: str,
                       metadata: EmbeddingMetadata) -> bool:
        """更新嵌入向量元数据"""
        pass

    @abstractmethod
    def exists(self, embedding_id: str) -> bool:
        """检查嵌入向量是否存在"""
        pass

    @abstractmethod
    def list_embeddings(self, content_type: Optional[ContentType] = None,
                       limit: int = 100, offset: int = 0) -> List[EmbeddingMetadata]:
        """列出存储的嵌入向量元数据"""
        pass

    @abstractmethod
    def get_stats(self) -> Dict:
        """获取存储统计信息"""
        pass
