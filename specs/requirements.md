# Requirements Document

## Introduction

Video Analysis Service 是一个独立的异步视频分析子服务，从主项目中提取视频处理核心能力，封装为两个后端 API。该服务接收包含视频 URL 列表和查询 prompt 的任务请求，异步完成视频下载、上传至 S3、分段、向量化（Nova MME）、存储至 S3 Vectors、语义检索，并将结果写入 S3。客户端通过 job_id 轮询获取最终结果。服务使用 missionId 标识已向量化的数据，支持跳过重复向量化直接进入检索流程。

## Glossary

- **Service**: Video Analysis Service 后端应用，提供 REST API 接口
- **Task_Submission_API**: 任务提交接口，接收分析请求并返回 job_id
- **Query_Result_API**: 结果查询接口，根据 job_id 返回分析结果
- **Job**: 一次完整的视频分析任务，由 job_id 唯一标识
- **Mission**: 由 missionId 标识的一组视频及其向量化数据，用于判断是否需要重新向量化
- **Video_Downloader**: 负责从外部 OSS URL 下载视频文件的组件
- **Video_Uploader**: 负责将视频文件上传至 AWS S3 Bucket 的组件
- **Video_Segmenter**: 负责将视频文件分割为固定时长片段的组件（复用主项目 VideoProcessor）
- **Embedding_Generator**: 负责调用 Nova MME 生成视频嵌入向量的组件（复用主项目 VideoEmbeddingGenerator）
- **Vector_Store**: S3 Vectors 后端，存储和查询嵌入向量（复用主项目 S3VectorBackend）
- **Retrieval_Engine**: 负责将 prompt 向量化并在 Vector_Store 中执行语义检索的组件
- **Result_Writer**: 负责将检索结果序列化并写入 S3 Bucket 的组件
- **Job_Store**: 任务状态和元数据的持久化存储（基于 S3 对象或本地 JSON）
- **OSS_URL**: 阿里云对象存储服务的视频文件 HTTP 下载地址
- **S3_Bucket**: AWS S3 存储桶，用于存放上传的视频文件和检索结果（桶名从配置读取）
- **S3_Vectors**: AWS S3 Vectors 服务，用于存储和查询 1024 维嵌入向量
- **Nova_MME**: Amazon Nova 2 Multimodal Embeddings 模型（amazon.nova-2-multimodal-embeddings-v1:0）

## Requirements

### Requirement 1: Task Submission

**User Story:** As an API client, I want to submit a video analysis task with a JSON payload containing missionId, videoList, and prompt, so that the service processes the videos asynchronously and I receive a job_id immediately.

#### Acceptance Criteria

1. WHEN the Task_Submission_API receives a valid JSON request containing missionId (string), videoList (non-empty array of URL strings), and prompt (non-empty string), THE Service SHALL return an HTTP 200 response containing a unique job_id within 2 seconds.
2. WHEN the Task_Submission_API receives a request with a missing or empty missionId field, THE Service SHALL return an HTTP 400 response with an error message specifying the missing field.
3. WHEN the Task_Submission_API receives a request with an empty videoList array, THE Service SHALL return an HTTP 400 response with an error message indicating that videoList is required.
4. WHEN the Task_Submission_API receives a request with a missing or empty prompt field, THE Service SHALL return an HTTP 400 response with an error message specifying the missing field.
5. WHEN the Task_Submission_API returns a job_id, THE Service SHALL initialize the Job status to "pending" in the Job_Store.

### Requirement 2: Mission-Based Deduplication

**User Story:** As an API client, I want the service to skip re-vectorization when a missionId has already been processed, so that repeated queries against the same video set complete faster.

#### Acceptance Criteria

1. WHEN the Service begins processing a Job and the missionId already has associated vector data in S3_Vectors, THE Service SHALL skip the video download, upload, segmentation, and vectorization steps and proceed directly to the retrieval step.
2. WHEN the Service begins processing a Job and the missionId has no associated vector data in S3_Vectors, THE Service SHALL execute the full pipeline: download, upload, segment, vectorize, and store vectors.
3. THE Service SHALL associate all vector data stored in S3_Vectors with the missionId from the request, using the missionId as a key prefix or index name for vector grouping.

### Requirement 3: Video Download from OSS

**User Story:** As the service, I want to download video files from Alibaba Cloud OSS URLs, so that the videos are available locally for processing.

#### Acceptance Criteria

1. WHEN the Video_Downloader receives a list of OSS_URL entries, THE Video_Downloader SHALL download each video file to a local temporary directory using HTTP GET requests.
2. WHEN the Video_Downloader encounters a download failure for a single URL (HTTP error, timeout, or network error), THE Video_Downloader SHALL retry the download up to 3 times with exponential backoff.
3. IF a video URL fails to download after all retries, THEN THE Video_Downloader SHALL log the failure, mark the specific URL as failed in the Job metadata, and continue processing the remaining URLs.
4. WHEN all downloads complete, THE Video_Downloader SHALL return the list of successfully downloaded local file paths along with their original URLs.

### Requirement 4: Video Upload to S3

**User Story:** As the service, I want to upload downloaded video files to an AWS S3 Bucket, so that the Nova MME model can access them via S3 URI for embedding generation.

#### Acceptance Criteria

1. WHEN the Video_Uploader receives a list of local video file paths, THE Video_Uploader SHALL upload each file to the configured S3_Bucket under the prefix "videos/{missionId}/".
2. THE Video_Uploader SHALL read the S3_Bucket name from the service configuration (environment variable or config file), not from hardcoded values.
3. WHEN a video file is successfully uploaded, THE Video_Uploader SHALL return the S3 URI (s3://{bucket}/{key}) for the uploaded file.
4. IF an S3 upload fails, THEN THE Video_Uploader SHALL retry the upload up to 3 times with exponential backoff and log the error.

### Requirement 5: Video Segmentation

**User Story:** As the service, I want to segment each uploaded video into fixed-duration clips, so that each segment can be independently vectorized by Nova MME.

#### Acceptance Criteria

1. WHEN the Video_Segmenter receives a video file path, THE Video_Segmenter SHALL split the video into segments of configurable duration (default 15 seconds).
2. WHEN the last segment of a video is shorter than the configured duration, THE Video_Segmenter SHALL include the remaining portion as a final segment.
3. THE Video_Segmenter SHALL produce a VideoSegment object for each segment containing segment_id, video_path, start_time, end_time, and segment_index.
4. WHEN a video file cannot be read or segmented, THE Video_Segmenter SHALL raise a VideoProcessingError with a descriptive message.

### Requirement 6: Video Vectorization

**User Story:** As the service, I want to generate 1024-dimensional embedding vectors for each video segment using Nova MME, so that the video content can be semantically searched.

#### Acceptance Criteria

1. WHEN the Embedding_Generator receives a VideoSegment with an S3 URI, THE Embedding_Generator SHALL call the Nova_MME model (amazon.nova-2-multimodal-embeddings-v1:0) to generate a 1024-dimensional embedding vector.
2. WHEN the Bedrock API returns a throttling or transient error, THE Embedding_Generator SHALL retry the request up to 3 times with exponential backoff.
3. IF the Bedrock API returns a non-retryable error (authentication failure, validation error), THEN THE Embedding_Generator SHALL raise a BedrockAPIError immediately without retrying.
4. THE Embedding_Generator SHALL process segments sequentially or with configurable concurrency (default max 5 concurrent calls) to respect API rate limits.

### Requirement 7: Vector Storage in S3 Vectors

**User Story:** As the service, I want to store all embedding vectors in S3 Vectors associated with the missionId, so that vectors can be queried later and deduplication can be performed.

#### Acceptance Criteria

1. WHEN the Service stores embedding vectors, THE Vector_Store SHALL use a vector index named with the missionId (or a consistent naming scheme that includes the missionId) in the S3 Vectors service.
2. THE Vector_Store SHALL store each embedding as a 1024-dimensional float32 vector with metadata including content_type, source_path, segment_start, segment_end, segment_index, and missionId.
3. WHEN storing a batch of vectors, THE Vector_Store SHALL respect the S3 Vectors batch limit of 500 vectors per API call and split larger batches automatically.
4. THE Vector_Store SHALL create the vector bucket and vector index automatically if they do not exist.

### Requirement 8: Semantic Retrieval

**User Story:** As the service, I want to convert the user's prompt into an embedding vector and search for the most relevant video segments, so that the analysis results answer the user's question.

#### Acceptance Criteria

1. WHEN the Retrieval_Engine receives a prompt string, THE Retrieval_Engine SHALL generate a text embedding using the Nova_MME model with TEXT_RETRIEVAL purpose.
2. WHEN the text embedding is generated, THE Retrieval_Engine SHALL query the S3_Vectors index associated with the current missionId for the top-k most similar video segments (default k=10).
3. THE Retrieval_Engine SHALL return results sorted by similarity score in descending order, each result containing segment metadata (video filename, start_time, end_time, similarity_score).
4. IF the prompt text is empty or contains only whitespace, THEN THE Retrieval_Engine SHALL raise a ValueError with a descriptive message.

### Requirement 9: Result Persistence

**User Story:** As the service, I want to write the retrieval results to S3 as a JSON file, so that the Query Result API can read and return them to the client.

#### Acceptance Criteria

1. WHEN the retrieval step completes, THE Result_Writer SHALL serialize the search results to a JSON file and upload the file to S3_Bucket under the prefix "results/{job_id}/".
2. THE Result_Writer SHALL include in the result JSON: job_id, missionId, prompt, result list (each with video_url, segment_index, start_time, end_time, similarity_score), total_results count, and completed_at timestamp.
3. WHEN the result file is successfully written to S3, THE Service SHALL update the Job status to "completed" in the Job_Store.
4. IF the result write to S3 fails, THEN THE Service SHALL update the Job status to "failed" with the error message in the Job_Store.

### Requirement 10: Query Result API

**User Story:** As an API client, I want to query the status and results of a submitted job by job_id, so that I can retrieve the analysis results when processing is complete.

#### Acceptance Criteria

1. WHEN the Query_Result_API receives a request with a valid job_id that has status "completed", THE Service SHALL read the result JSON from S3_Bucket at "results/{job_id}/" and return it in the HTTP response with status 200.
2. WHEN the Query_Result_API receives a request with a valid job_id that has status "pending" or "processing", THE Service SHALL return an HTTP 200 response with a JSON body containing the job_id, current status, and a message indicating the job is not yet complete.
3. WHEN the Query_Result_API receives a request with a valid job_id that has status "failed", THE Service SHALL return an HTTP 200 response with a JSON body containing the job_id, status "failed", and the error message.
4. WHEN the Query_Result_API receives a request with a job_id that does not exist in the Job_Store, THE Service SHALL return an HTTP 404 response with an error message indicating the job was not found.

### Requirement 11: Asynchronous Job Processing

**User Story:** As the service, I want to process video analysis jobs asynchronously in a background worker, so that the Task Submission API responds immediately without blocking.

#### Acceptance Criteria

1. WHEN a Job is created by the Task_Submission_API, THE Service SHALL enqueue the Job for background processing and update the Job status to "processing" when a worker picks up the Job.
2. WHILE a Job is being processed, THE Service SHALL update the Job status in the Job_Store to reflect the current processing stage (downloading, uploading, segmenting, vectorizing, retrieving, writing_results).
3. IF an unhandled exception occurs during Job processing, THEN THE Service SHALL update the Job status to "failed" with the exception details and log the full stack trace.
4. THE Service SHALL process one Job at a time per worker to avoid resource contention (configurable concurrency for future scaling).

### Requirement 12: Service Configuration

**User Story:** As a service operator, I want to configure the service through environment variables and a configuration file, so that deployment settings can be managed without code changes.

#### Acceptance Criteria

1. THE Service SHALL read the following configuration from environment variables: AWS_REGION, AWS_S3_VIDEOS_BUCKET, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY (or AWS_PROFILE), AWS_S3_VECTORS_BUCKET, and SERVICE_PORT (default 8000).
2. THE Service SHALL read optional configuration from environment variables: SEGMENT_DURATION (default 15), EMBEDDING_DIM (default 1024), MAX_CONCURRENT_CALLS (default 5), and TOP_K_RESULTS (default 10).
3. IF a required configuration value (AWS_REGION, AWS_S3_VIDEOS_BUCKET, AWS_S3_VECTORS_BUCKET) is missing, THEN THE Service SHALL fail to start and log a clear error message specifying the missing configuration.

### Requirement 13: Error Handling and Logging

**User Story:** As a service operator, I want comprehensive error handling and structured logging, so that I can diagnose issues in production.

#### Acceptance Criteria

1. THE Service SHALL log all API requests with request_id, method, path, and response status code at INFO level.
2. WHEN an error occurs during Job processing, THE Service SHALL log the error with job_id, missionId, processing stage, error type, and error message at ERROR level.
3. THE Service SHALL use the existing project exception hierarchy (VideoProcessingError, BedrockAPIError, VectorStoreError) for domain-specific errors.
4. IF an unexpected exception occurs in an API handler, THEN THE Service SHALL return an HTTP 500 response with a generic error message and log the full exception details.
