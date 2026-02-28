# Design Document: Video Analysis Service

## Overview

Video Analysis Service 是一个独立的异步视频分析子服务，以 REST API 形式暴露两个端点（任务提交 + 结果查询），复用主项目的视频处理核心能力（`VideoProcessor`、`VideoEmbeddingGenerator`、`S3VectorBackend`、`RetrievalEngine`），新增视频下载、上传、任务编排和结果持久化能力。

服务采用 FastAPI 框架，后台通过 `asyncio` 任务队列异步执行视频分析流水线。任务状态和结果通过 S3 持久化，向量数据通过 S3 Vectors 按 missionId 索引存储，支持跳过重复向量化的去重机制。

### Key Design Decisions

1. **FastAPI + asyncio**：轻量级异步框架，无需额外消息队列依赖，单进程内通过 `asyncio.Queue` 实现后台任务处理。未来可替换为 SQS/Celery。
2. **复用主项目组件**：直接 import `src/` 下的 `VideoProcessor`、`VideoEmbeddingGenerator`、`S3VectorBackend`，避免代码重复。
3. **S3 作为 Job Store**：任务状态以 JSON 文件存储在 S3 `jobs/{job_id}/status.json`，无需引入数据库。
4. **missionId 作为 S3 Vectors index name**：每个 mission 对应一个独立的 vector index，天然支持去重检查（index 存在 = 已向量化）。
5. **子目录部署**：服务代码放在 `service/` 子目录，与主项目 `src/` 平级，通过 Python path 引用主项目模块。

## Architecture

```mermaid
graph TB
    Client[API Client] -->|POST /analyze| API[FastAPI App]
    Client -->|GET /jobs/job_id| API

    API -->|enqueue| Queue[asyncio.Queue]
    Queue -->|dequeue| Worker[Background Worker]

    Worker --> Dedup{missionId exists in S3 Vectors?}

    Dedup -->|Yes| Retrieve[Retrieval Engine]
    Dedup -->|No| Download[Video Downloader]

    Download -->|HTTP GET| OSS[Alibaba Cloud OSS]
    Download --> Upload[Video Uploader]
    Upload -->|boto3 s3| S3Bucket[AWS S3 Bucket]
    Upload --> Segment[Video Segmenter]
    Segment --> Vectorize[Embedding Generator]
    Vectorize -->|Nova MME| Bedrock[Amazon Bedrock]
    Vectorize --> Store[Vector Store]
    Store -->|s3vectors| S3Vectors[S3 Vectors Service]
    Store --> Retrieve

    Retrieve -->|query| S3Vectors
    Retrieve --> Writer[Result Writer]
    Writer -->|write JSON| S3Bucket
    Writer --> JobStore[Job Store on S3]

    API -->|read status| JobStore
    API -->|read result| S3Bucket
```


### Request Flow

```mermaid
sequenceDiagram
    participant C as Client
    participant A as FastAPI
    participant Q as Task Queue
    participant W as Worker
    participant S3 as S3 Bucket
    participant SV as S3 Vectors

    C->>A: POST /analyze {missionId, videoList, prompt}
    A->>A: Validate request
    A->>S3: Write jobs/{job_id}/status.json (pending)
    A->>Q: Enqueue job
    A-->>C: 200 {job_id}

    Q->>W: Dequeue job
    W->>S3: Update status to processing
    W->>SV: Check if missionId index exists

    alt missionId not vectorized
        W->>W: Download videos from OSS
        W->>S3: Upload videos to videos/{missionId}/
        W->>W: Segment videos
        W->>W: Generate embeddings via Nova MME
        W->>SV: Store vectors in missionId index
    end

    W->>W: Generate prompt embedding
    W->>SV: Query top-k similar segments
    W->>S3: Write results/{job_id}/result.json
    W->>S3: Update status to completed

    C->>A: GET /jobs/{job_id}
    A->>S3: Read status.json
    A->>S3: Read result.json if completed
    A-->>C: 200 {status, results}
```


## Components and Interfaces

### 1. FastAPI Application (`service/app.py`)

REST API 入口，提供两个端点和应用生命周期管理。

```python
app = FastAPI(title="Video Analysis Service")

@app.on_event("startup")
async def startup():
    """初始化配置、启动后台 worker。"""

@app.post("/analyze", response_model=AnalyzeResponse)
async def submit_task(request: AnalyzeRequest) -> AnalyzeResponse:
    """验证请求，生成 job_id，初始化 Job 状态为 pending，入队后台任务。"""

@app.get("/jobs/{job_id}", response_model=JobStatusResponse)
async def query_result(job_id: str) -> JobStatusResponse:
    """读取 Job 状态；如果 completed 则从 S3 读取并附带结果 JSON。"""
```

### 2. Request/Response Models (`service/models.py`)

使用 Pydantic `BaseModel` 做 API 层校验，内部流转使用 `@dataclass`。

```python
# API models (Pydantic)
class AnalyzeRequest(BaseModel):
    missionId: str          # 非空
    videoList: List[str]    # 非空 URL 列表
    prompt: str             # 非空

class AnalyzeResponse(BaseModel):
    job_id: str

class JobStatusResponse(BaseModel):
    job_id: str
    status: str             # pending | processing | completed | failed
    message: Optional[str] = None
    result: Optional[AnalysisResult] = None

# Internal models (dataclass)
@dataclass
class JobMetadata:
    job_id: str
    mission_id: str
    video_list: List[str]
    prompt: str
    status: str             # pending | processing | completed | failed
    stage: Optional[str]    # downloading | uploading | segmenting | vectorizing | retrieving | writing_results
    error_message: Optional[str] = None
    created_at: str = ""    # ISO 8601
    updated_at: str = ""    # ISO 8601
    failed_urls: Optional[List[str]] = None

@dataclass
class AnalysisResult:
    job_id: str
    mission_id: str
    prompt: str
    results: List[SegmentResult]
    total_results: int
    completed_at: str       # ISO 8601

@dataclass
class SegmentResult:
    video_url: str
    segment_index: int
    start_time: float
    end_time: float
    similarity_score: float
```

### 3. Service Configuration (`service/config.py`)

```python
@dataclass
class ServiceConfig:
    aws_region: str
    s3_bucket: str
    s3_vector_bucket: str
    service_port: int = 8000
    segment_duration: int = 15
    embedding_dim: int = 1024
    max_concurrent_calls: int = 5
    top_k_results: int = 10

    @classmethod
    def from_env(cls) -> 'ServiceConfig':
        """从环境变量加载，缺少必需项时抛出 ConfigurationError。"""
```

### 4. Video Downloader (`service/video_downloader.py`)

从阿里云 OSS URL 下载视频到本地临时目录。

```python
class VideoDownloader:
    async def download_videos(
        self, urls: List[str], temp_dir: str
    ) -> List[DownloadResult]:
        """并发下载视频，每个 URL 最多重试 3 次（指数退避）。"""

    async def _download_single(
        self, url: str, dest_path: str, max_retries: int = 3
    ) -> DownloadResult:
        """单个文件下载，含重试逻辑。"""

@dataclass
class DownloadResult:
    url: str
    local_path: Optional[str]
    success: bool
    error: Optional[str] = None
```

### 5. Video Uploader (`service/video_uploader.py`)

将本地视频文件上传至 S3 Bucket。

```python
class VideoUploader:
    def __init__(self, s3_client, bucket_name: str):
        pass

    async def upload_videos(
        self, file_paths: List[str], mission_id: str
    ) -> List[UploadResult]:
        """上传文件到 s3://{bucket}/videos/{mission_id}/，每个文件最多重试 3 次。"""

@dataclass
class UploadResult:
    local_path: str
    s3_uri: str
    success: bool
    error: Optional[str] = None
```

### 6. Job Store (`service/job_store.py`)

基于 S3 的任务状态持久化。

```python
class JobStore:
    def __init__(self, s3_client, bucket_name: str):
        pass

    async def create_job(self, job: JobMetadata) -> None:
        """写入 jobs/{job_id}/status.json。"""

    async def update_status(
        self, job_id: str, status: str, stage: Optional[str] = None,
        error_message: Optional[str] = None
    ) -> None:
        """更新 Job 状态。"""

    async def get_job(self, job_id: str) -> Optional[JobMetadata]:
        """读取 Job 状态，不存在返回 None。"""
```

### 7. Result Writer (`service/result_writer.py`)

将检索结果序列化为 JSON 并写入 S3。

```python
class ResultWriter:
    def __init__(self, s3_client, bucket_name: str):
        pass

    async def write_result(self, job_id: str, result: AnalysisResult) -> str:
        """写入 results/{job_id}/result.json，返回 S3 key。"""

    async def read_result(self, job_id: str) -> Optional[AnalysisResult]:
        """读取结果 JSON，不存在返回 None。"""
```

### 8. Pipeline Orchestrator (`service/pipeline.py`)

编排完整的视频分析流水线，由 background worker 调用。

```python
class Pipeline:
    def __init__(
        self, config: ServiceConfig,
        downloader: VideoDownloader,
        uploader: VideoUploader,
        processor: VideoProcessor,              # 复用主项目
        embedding_generator: VideoEmbeddingGenerator,  # 复用主项目
        vector_backend: S3VectorBackend,        # 复用主项目
        job_store: JobStore,
        result_writer: ResultWriter
    ):
        pass

    async def execute(self, job: JobMetadata) -> None:
        """
        执行完整流水线：
        1. 检查 missionId 去重
        2. 下载视频（如需）
        3. 上传至 S3（如需）
        4. 分段（如需）
        5. 向量化并存储（如需）
        6. 语义检索
        7. 写入结果
        每个阶段更新 Job status/stage。
        """

    def _check_mission_exists(self, mission_id: str) -> bool:
        """检查 S3 Vectors 中是否已存在该 missionId 的 index。"""
```

### 9. Background Worker (`service/worker.py`)

从 asyncio.Queue 消费任务并执行 Pipeline。

```python
class BackgroundWorker:
    def __init__(self, queue: asyncio.Queue, pipeline: Pipeline):
        pass

    async def run(self) -> None:
        """持续从队列取任务，逐个执行 Pipeline。异常时更新 Job 为 failed。"""
```

### Component Reuse from Main Project

| Component | Main Project Module | Usage in Service |
|---|---|---|
| Video Segmentation | `src.video_processor.VideoProcessor` | `segment_video()` for splitting |
| Embedding Generation | `src.video_embedding_generator.VideoEmbeddingGenerator` | `generate_video_embedding()` + `generate_text_embedding()` |
| Vector Storage | `src.backends.s3_vector_backend.S3VectorBackend` | `store_batch()` + `query()` |
| Data Models | `src.models.VideoSegment`, `EmbeddingMetadata` | Internal data passing |
| Exceptions | `src.exceptions.*` | Error handling |


## Data Models

### Job Lifecycle States

```mermaid
stateDiagram-v2
    [*] --> pending: POST /analyze
    pending --> processing: Worker picks up
    processing --> completed: Pipeline success
    processing --> failed: Unhandled exception
    completed --> [*]
    failed --> [*]
```

### Processing Stages (within `processing` status)

```
downloading -> uploading -> segmenting -> vectorizing -> retrieving -> writing_results
```

When missionId already exists in S3 Vectors, the pipeline skips directly to `retrieving`.

### S3 Object Layout

```
s3://{bucket}/
  jobs/{job_id}/
    status.json              # JobMetadata serialized
  videos/{missionId}/
    video_001.mp4            # Uploaded video files
    video_002.mp4
  results/{job_id}/
    result.json              # AnalysisResult serialized
```

### S3 Vectors Layout

Each missionId maps to a dedicated vector index within a shared vector bucket:

```
Vector Bucket: {s3_vector_bucket}
  Index: "mission_{missionId_1}"
    vector_0: {embedding: float32[1024], metadata: {...}}
    vector_1: {embedding: float32[1024], metadata: {...}}
  Index: "mission_{missionId_2}"
    ...
```

Vector metadata schema per entry:

```json
{
  "content_type": "video",
  "source_path": "s3://{bucket}/videos/{missionId}/video_001.mp4",
  "segment_start": 0.0,
  "segment_end": 15.0,
  "segment_index": 0,
  "missionId": "abc123"
}
```

### Result JSON Schema

```json
{
  "job_id": "uuid-string",
  "mission_id": "mission-abc",
  "prompt": "person walking in the park",
  "results": [
    {
      "video_url": "https://oss.example.com/video1.mp4",
      "segment_index": 3,
      "start_time": 45.0,
      "end_time": 60.0,
      "similarity_score": 0.92
    }
  ],
  "total_results": 10,
  "completed_at": "2024-01-15T10:30:00Z"
}
```

### Status JSON Schema

```json
{
  "job_id": "uuid-string",
  "mission_id": "mission-abc",
  "video_list": ["https://oss.example.com/v1.mp4"],
  "prompt": "person walking",
  "status": "processing",
  "stage": "vectorizing",
  "error_message": null,
  "created_at": "2024-01-15T10:28:00Z",
  "updated_at": "2024-01-15T10:29:30Z",
  "failed_urls": []
}
```


## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Valid request produces unique job_id with pending status

*For any* valid `AnalyzeRequest` (non-empty missionId, non-empty videoList, non-empty prompt), submitting it to the Task Submission API should return a unique job_id, and immediately reading the Job Store for that job_id should yield status "pending".

**Validates: Requirements 1.1, 1.5**

### Property 2: Invalid requests are rejected with HTTP 400

*For any* `AnalyzeRequest` where missionId is empty/missing, OR videoList is empty, OR prompt is empty/whitespace-only, the Task Submission API should return HTTP 400 with an error message identifying the invalid field, and no job should be created in the Job Store.

**Validates: Requirements 1.2, 1.3, 1.4**

### Property 3: Download results correctly partition URLs into success and failure

*For any* list of URLs where some succeed and some fail (after retries), the `VideoDownloader` should return a result list where: (a) successful entries have a valid local file path and their original URL, (b) failed entries are marked with the error, and (c) the union of successful and failed URLs equals the original input list.

**Validates: Requirements 3.3, 3.4**

### Property 4: Retryable operations retry up to 3 times with exponential backoff

*For any* retryable operation (video download, S3 upload, Bedrock API call) that encounters a transient error, the operation should be retried up to 3 times before failing. Non-retryable errors (authentication, validation) should raise immediately with zero retries.

**Validates: Requirements 3.2, 4.4, 6.2, 6.3**

### Property 5: S3 upload key format and URI correctness

*For any* video file path and missionId, uploading the file should produce an S3 URI matching the pattern `s3://{bucket}/videos/{missionId}/{filename}`, where bucket comes from configuration and filename is derived from the local path.

**Validates: Requirements 4.1, 4.3**

### Property 6: Video segmentation produces correct time-covering segments

*For any* video of duration D and configured segment duration S, segmentation should produce `ceil(D/S)` segments where: (a) each segment has a valid segment_id, video_path, start_time, end_time, and segment_index, (b) segments are contiguous (segment[i].end_time == segment[i+1].start_time), (c) the first segment starts at 0 and the last segment ends at D, and (d) all segments except possibly the last have duration S.

**Validates: Requirements 5.1, 5.2, 5.3**

### Property 7: Invalid video input raises VideoProcessingError

*For any* invalid video file path (non-existent, corrupt, unsupported format), the Video Segmenter should raise a `VideoProcessingError` with a descriptive message.

**Validates: Requirements 5.4**

### Property 8: Embedding output dimension invariant

*For any* VideoSegment with a valid S3 URI, the Embedding Generator should produce a numpy array of exactly 1024 float32 values.

**Validates: Requirements 6.1**

### Property 9: Vector storage associates data with missionId and includes complete metadata

*For any* set of embeddings stored for a given missionId, all vectors should be stored in an index named with that missionId, and each vector's metadata should contain content_type, source_path, segment_start, segment_end, segment_index, and missionId.

**Validates: Requirements 2.3, 7.1, 7.2**

### Property 10: Batch vector storage respects 500-vector API limit

*For any* batch of N vectors where N > 500, the Vector Store should split the batch into `ceil(N/500)` separate API calls, each containing at most 500 vectors, and the total number of vectors stored should equal N.

**Validates: Requirements 7.3**

### Property 11: Retrieval results are sorted by similarity descending and scoped to missionId

*For any* non-empty prompt and missionId with stored vectors, the Retrieval Engine should return at most top-k results, all from the specified missionId's index, sorted by similarity_score in descending order, each containing video filename, start_time, end_time, and similarity_score.

**Validates: Requirements 8.2, 8.3**

### Property 12: Empty or whitespace-only prompt raises ValueError

*For any* string composed entirely of whitespace characters (including empty string), the Retrieval Engine should raise a `ValueError` with a descriptive message.

**Validates: Requirements 8.4**

### Property 13: Result serialization round trip

*For any* valid `AnalysisResult` object, serializing it to JSON via `ResultWriter.write_result()` and then reading it back via `ResultWriter.read_result()` should produce an equivalent `AnalysisResult` with all fields preserved: job_id, mission_id, prompt, results list, total_results, and completed_at.

**Validates: Requirements 9.1, 9.2**

### Property 14: Job status reflects pipeline outcome

*For any* job that completes the pipeline successfully, the final Job Store status should be "completed". *For any* job where an unhandled exception occurs during processing, the final status should be "failed" with the exception details in error_message. *For any* job where the result write to S3 fails, the status should be "failed".

**Validates: Requirements 9.3, 9.4, 11.3**

### Property 15: Query Result API returns correct response per job state

*For any* job_id, the Query Result API should: return 200 with result JSON when status is "completed", return 200 with status and message when status is "pending" or "processing", return 200 with status "failed" and error message when status is "failed", and return 404 when the job_id does not exist.

**Validates: Requirements 10.1, 10.2, 10.3, 10.4**

### Property 16: Processing stages update in correct order

*For any* job that goes through the full pipeline (no deduplication skip), the Job Store stage field should transition through the sequence: downloading, uploading, segmenting, vectorizing, retrieving, writing_results. When missionId already exists, the sequence should start at retrieving.

**Validates: Requirements 11.1, 11.2**

### Property 17: Configuration loading round trip with defaults

*For any* set of environment variables containing all required keys (AWS_REGION, AWS_S3_VIDEOS_BUCKET, AWS_S3_VECTORS_BUCKET), `ServiceConfig.from_env()` should produce a config object where required fields match the env values, and optional fields (SEGMENT_DURATION, EMBEDDING_DIM, MAX_CONCURRENT_CALLS, TOP_K_RESULTS) use the env value if present or the documented default otherwise.

**Validates: Requirements 12.1, 12.2**

### Property 18: Missing required configuration raises error

*For any* subset of required configuration keys (AWS_REGION, AWS_S3_VIDEOS_BUCKET, AWS_S3_VECTORS_BUCKET) that is missing from the environment, `ServiceConfig.from_env()` should raise a `ConfigurationError` with a message specifying the missing key.

**Validates: Requirements 12.3**

### Property 19: Unexpected API exceptions return HTTP 500

*For any* unexpected exception raised within an API handler, the service should return an HTTP 500 response with a generic error message that does not leak internal details.

**Validates: Requirements 13.4**


## Error Handling

### Exception Hierarchy

The service reuses the existing project exception hierarchy and adds service-specific exceptions:

```
VideoAnalysisError (base)
├── VideoProcessingError          # Video segmentation failures
├── BedrockAPIError               # Nova MME API failures
├── VectorStoreError              # S3 Vectors failures
│   ├── VectorStoreBackendError
│   └── VectorStoreConfigError
├── ConfigurationError            # Missing/invalid config
├── VideoDownloadError (new)      # OSS download failures
├── VideoUploadError (new)        # S3 upload failures
├── JobNotFoundError (new)        # Job ID not in store
└── ResultWriteError (new)        # Result JSON write failures
```

New exceptions are added to `src/exceptions.py` following the existing pattern.

### Error Handling Strategy by Layer

**API Layer (FastAPI handlers)**:
- Pydantic validation errors: automatic 422 response (FastAPI built-in)
- Custom validation (empty fields): HTTP 400 with field-specific message
- `JobNotFoundError`: HTTP 404
- All other exceptions: HTTP 500 with generic message, full details logged

**Pipeline Layer (worker/pipeline)**:
- Each pipeline stage wrapped in try/except
- On failure: update Job status to "failed" with error details, log full stack trace
- Partial failures (e.g., some downloads fail): continue processing remaining items, record failures in job metadata

**Service Layer (downloader, uploader, etc.)**:
- Transient errors (network, throttling): retry up to 3 times with exponential backoff (base=1s, factor=2)
- Non-retryable errors: raise immediately with descriptive message
- Resource cleanup: use `tempfile.TemporaryDirectory` context manager for downloaded files

### Retry Configuration

```python
RETRY_CONFIG = {
    "max_retries": 3,
    "base_delay": 1.0,       # seconds
    "backoff_factor": 2.0,   # exponential multiplier
    "retryable_exceptions": [
        ConnectionError,
        TimeoutError,
        "ThrottlingException",
        "ServiceUnavailableException"
    ]
}
```

## Testing Strategy

### Dual Testing Approach

The service uses both unit tests and property-based tests for comprehensive coverage:

- **Unit tests** (`pytest`): Specific examples, edge cases, integration points, error conditions
- **Property-based tests** (`hypothesis`): Universal properties across randomly generated inputs

### Property-Based Testing Configuration

- Library: `hypothesis>=6.92.0`
- Minimum iterations: 100 per property test
- Each property test references its design document property with a tag comment
- Tag format: `# Feature: video-analysis-service, Property {N}: {title}`
- Each correctness property is implemented by a single property-based test

### Test File Organization

```
tests/
├── test_service_api.py                      # API endpoint unit tests
├── test_service_api_properties.py           # Properties 1, 2, 15, 19
├── test_video_downloader.py                 # Downloader unit tests
├── test_video_downloader_properties.py      # Properties 3, 4
├── test_video_uploader.py                   # Uploader unit tests
├── test_video_uploader_properties.py        # Properties 4, 5
├── test_service_pipeline.py                 # Pipeline unit + integration tests
├── test_service_pipeline_properties.py      # Properties 14, 16
├── test_service_segmentation_properties.py  # Properties 6, 7
├── test_service_embedding_properties.py     # Property 8
├── test_service_vector_store_properties.py  # Properties 9, 10
├── test_service_retrieval_properties.py     # Properties 11, 12
├── test_service_result_writer.py            # Result writer unit tests
├── test_service_result_properties.py        # Property 13
├── test_service_config.py                   # Config unit tests
├── test_service_config_properties.py        # Properties 17, 18
└── test_job_store.py                        # Job store unit tests
```

### Unit Test Coverage

Unit tests focus on:
- API endpoint happy paths and error responses
- Mocked external service interactions (S3, Bedrock, OSS)
- Edge cases: empty inputs, network timeouts, malformed responses
- Integration between pipeline stages
- Job state machine transitions
- Mission deduplication (skip vs full pipeline)

### Property Test to Design Property Mapping

| Test File | Properties Covered |
|---|---|
| `test_service_api_properties.py` | 1 (valid request), 2 (invalid request), 15 (query per state), 19 (500 on error) |
| `test_video_downloader_properties.py` | 3 (result partitioning), 4 (retry behavior) |
| `test_video_uploader_properties.py` | 4 (retry behavior), 5 (S3 key format) |
| `test_service_segmentation_properties.py` | 6 (segment coverage), 7 (invalid video error) |
| `test_service_embedding_properties.py` | 8 (1024-dim output) |
| `test_service_vector_store_properties.py` | 9 (missionId + metadata), 10 (batch splitting) |
| `test_service_retrieval_properties.py` | 11 (sorted results), 12 (empty prompt error) |
| `test_service_result_properties.py` | 13 (serialization round trip) |
| `test_service_pipeline_properties.py` | 14 (job status outcome), 16 (stage ordering) |
| `test_service_config_properties.py` | 17 (config loading), 18 (missing config error) |

### Hypothesis Strategies

Key custom strategies for generating test data:

```python
from hypothesis import strategies as st
import numpy as np

# Valid AnalyzeRequest fields
mission_ids = st.text(min_size=1, max_size=64, alphabet=st.characters(
    whitelist_categories=("L", "N")))
video_urls = st.lists(
    st.from_regex(r"https://[a-z]+\.oss\.[a-z]+\.com/[a-z0-9]+\.mp4",
                  fullmatch=True),
    min_size=1, max_size=10)
prompts = st.text(min_size=1, max_size=500).filter(lambda s: s.strip())

# Whitespace-only strings (for Property 12)
whitespace_strings = st.text(
    alphabet=st.characters(whitelist_categories=("Z",)),
    min_size=0, max_size=50)

# 1024-dim float32 embeddings (for Property 8)
embeddings_1024 = st.lists(
    st.floats(min_value=-1.0, max_value=1.0,
              allow_nan=False, allow_infinity=False),
    min_size=1024, max_size=1024
).map(lambda x: np.array(x, dtype=np.float32))

# Batch sizes for splitting tests (for Property 10)
batch_sizes = st.integers(min_value=1, max_value=2000)

# Video/segment durations (for Property 6)
video_durations = st.floats(min_value=1.0, max_value=3600.0,
                            allow_nan=False, allow_infinity=False)
segment_durations = st.integers(min_value=5, max_value=120)
```
