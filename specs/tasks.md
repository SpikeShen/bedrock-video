# Implementation Plan: Video Analysis Service

## Overview

Build an async video analysis microservice under `service/` that exposes two REST API endpoints (task submission and result query). The service reuses core components from the main project (`VideoProcessor`, `VideoEmbeddingGenerator`, `S3VectorBackend`) and adds video downloading from OSS, S3 uploading, job management, result persistence, and mission-based deduplication. Implementation uses Python 3.9+ with FastAPI and asyncio.

## Tasks

- [x] 1. Set up service project structure and configuration
  - [x] 1.1 Create `service/` directory with `__init__.py`, `main.py`, `config.py`, `models.py`, `exceptions.py`
    - `main.py`: FastAPI app factory with lifespan, CORS, request logging middleware
    - `config.py`: `ServiceConfig` dataclass with `from_env()` loading AWS_REGION, AWS_S3_VIDEOS_BUCKET, AWS_S3_VECTORS_BUCKET, SERVICE_PORT (default 8000), SEGMENT_DURATION (default 15), EMBEDDING_DIM (default 1024), MAX_CONCURRENT_CALLS (default 5), TOP_K_RESULTS (default 10)
    - `models.py`: Pydantic models for API request/response: `TaskSubmitRequest` (missionId, videoList, prompt), `TaskSubmitResponse` (job_id), `JobStatusResponse` (job_id, status, message, result), `ResultPayload` (job_id, missionId, prompt, results list, total_results, completed_at)
    - `exceptions.py`: Service-specific exceptions inheriting from project base (`ServiceConfigError`, `DownloadError`, `UploadError`, `JobNotFoundError`)
    - Fail startup if required config (AWS_REGION, AWS_S3_VIDEOS_BUCKET, AWS_S3_VECTORS_BUCKET) is missing with clear error log
    - _Requirements: 12.1, 12.2, 12.3, 13.3_

  - [x] 1.2 Create `service/requirements.txt` with FastAPI, uvicorn, httpx, and reference to parent project deps
    - _Requirements: 12.1_

- [x] 2. Implement Job Store for task state management
  - [x] 2.1 Create `service/job_store.py` with `JobStore` class
    - In-memory dict backed store with job metadata: job_id, missionId, status, created_at, updated_at, error_message, processing_stage, failed_urls
    - Methods: `create_job(missionId, videoList, prompt) -> str` (returns job_id, status="pending"), `get_job(job_id) -> dict`, `update_status(job_id, status, stage=None, error=None)`, `mark_url_failed(job_id, url, error)`
    - Status values: pending, processing, downloading, uploading, segmenting, vectorizing, retrieving, writing_results, completed, failed
    - Thread-safe operations using asyncio.Lock
    - _Requirements: 1.5, 11.1, 11.2, 11.3, 10.4_

  - [ ]* 2.2 Write unit tests for JobStore
    - Test create_job returns unique job_id with pending status
    - Test get_job raises JobNotFoundError for unknown id
    - Test status transitions and stage tracking
    - _Requirements: 1.5, 11.2_

- [x] 3. Implement Task Submission and Query Result API endpoints
  - [x] 3.1 Create `service/routes.py` with FastAPI router
    - `POST /api/v1/analyze`: Validate request body (missionId non-empty, videoList non-empty, prompt non-empty), create job in JobStore, enqueue background task, return job_id with HTTP 200 within 2 seconds
    - Return HTTP 400 with specific field error for missing/empty missionId, empty videoList, missing/empty prompt
    - `GET /api/v1/jobs/{job_id}`: Return job status and result based on current state
      - status "completed": read result JSON from S3 and return with HTTP 200
      - status "pending"/"processing"/stage statuses: return job_id + status + message with HTTP 200
      - status "failed": return job_id + status + error_message with HTTP 200
      - unknown job_id: return HTTP 404
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 10.1, 10.2, 10.3, 10.4_

  - [ ]* 3.2 Write unit tests for API endpoints
    - Test valid submission returns 200 with job_id
    - Test missing missionId returns 400
    - Test empty videoList returns 400
    - Test missing prompt returns 400
    - Test query completed job returns result
    - Test query pending job returns status message
    - Test query unknown job_id returns 404
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 10.1, 10.2, 10.3, 10.4_


- [x] 4. Implement request logging middleware
  - [x] 4.1 Add middleware to `service/main.py`
    - Generate unique request_id per request
    - Log request_id, method, path at INFO level on request
    - Log request_id, method, path, status_code at INFO level on response
    - Catch unhandled exceptions in API handlers, return HTTP 500 with generic error, log full exception at ERROR level
    - _Requirements: 13.1, 13.4_

- [x] 5. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 6. Implement Video Downloader
  - [x] 6.1 Create `service/video_downloader.py` with `VideoDownloader` class
    - Async method `download_videos(urls: List[str]) -> List[DownloadResult]` where `DownloadResult` contains url, local_path (or None), success, error
    - Download each video from OSS URL via HTTP GET to a temp directory
    - Retry up to 3 times with exponential backoff on HTTP errors, timeouts, network errors
    - On final failure: log error, mark URL as failed, continue with remaining URLs
    - Return list of successfully downloaded file paths with their original URLs
    - Use `httpx.AsyncClient` for async HTTP downloads
    - _Requirements: 3.1, 3.2, 3.3, 3.4_

  - [ ]* 6.2 Write unit tests for VideoDownloader
    - Test successful download returns local path
    - Test retry on transient HTTP error (mock 3 failures then success)
    - Test final failure after 3 retries logs and continues
    - Test multiple URLs with partial failures returns successful subset
    - _Requirements: 3.1, 3.2, 3.3, 3.4_

- [x] 7. Implement Video Uploader
  - [x] 7.1 Create `service/video_uploader.py` with `VideoUploader` class
    - Async method `upload_videos(file_paths: List[str], mission_id: str) -> List[UploadResult]` where `UploadResult` contains local_path, s3_uri (or None), success, error
    - Upload each file to S3 under prefix `videos/{missionId}/`
    - Read bucket name from `ServiceConfig`, never hardcode
    - Return S3 URI `s3://{bucket}/{key}` for each successful upload
    - Retry up to 3 times with exponential backoff on S3 upload failure, log errors
    - _Requirements: 4.1, 4.2, 4.3, 4.4_

  - [ ]* 7.2 Write unit tests for VideoUploader
    - Test successful upload returns correct S3 URI format
    - Test S3 key uses `videos/{missionId}/` prefix
    - Test retry on transient S3 error
    - _Requirements: 4.1, 4.2, 4.3_

- [x] 8. Implement Pipeline Orchestrator
  - [x] 8.1 Create `service/pipeline.py` with `PipelineOrchestrator` class
    - Coordinates the full async pipeline for a single job:
      1. Check mission deduplication: query S3 Vectors for existing index with missionId → if vectors exist, skip to step 6
      2. Download videos via `VideoDownloader` (update job stage to "downloading")
      3. Upload videos to S3 via `VideoUploader` (update job stage to "uploading")
      4. Segment videos via `VideoProcessor` (update job stage to "segmenting"), produce `VideoSegment` objects with s3_uri set
      5. Generate embeddings via `VideoEmbeddingGenerator` with configurable concurrency (default 5), store in S3 Vectors with missionId as index name (update job stage to "vectorizing")
      6. Generate text embedding for prompt via Nova MME, query S3 Vectors index for top-k results (update job stage to "retrieving")
      7. Write results JSON to S3 at `results/{job_id}/` via `ResultWriter` (update job stage to "writing_results")
      8. Update job status to "completed"
    - On unhandled exception: update job status to "failed" with error details, log full stack trace
    - Respect S3 Vectors batch limit of 500 vectors per API call
    - Associate all vectors with missionId using index naming
    - _Requirements: 2.1, 2.2, 2.3, 5.1, 5.2, 5.3, 5.4, 6.1, 6.2, 6.3, 6.4, 7.1, 7.2, 7.3, 7.4, 8.1, 8.2, 8.3, 8.4, 11.2, 11.3_

  - [ ]* 8.2 Write unit tests for PipelineOrchestrator
    - Test deduplication: when missionId vectors exist, skip download/upload/segment/vectorize
    - Test full pipeline: all stages execute in order when no existing vectors
    - Test failure handling: unhandled exception sets job to "failed"
    - Test stage updates: each stage correctly updates job status
    - _Requirements: 2.1, 2.2, 11.2, 11.3_

- [x] 9. Implement Result Writer
  - [x] 9.1 Create `service/result_writer.py` with `ResultWriter` class
    - Method `write_results(job_id, mission_id, prompt, search_results) -> str`
    - Serialize results to JSON: job_id, missionId, prompt, results list (each with video_url, segment_index, start_time, end_time, similarity_score), total_results count, completed_at ISO timestamp
    - Upload JSON to S3 at `results/{job_id}/result.json`
    - Return S3 URI of written file
    - On S3 write failure, raise exception (caller handles job status update)
    - _Requirements: 9.1, 9.2, 9.3, 9.4_

  - [ ]* 9.2 Write unit tests for ResultWriter
    - Test result JSON contains all required fields
    - Test S3 key follows `results/{job_id}/` pattern
    - Test completed_at is valid ISO timestamp
    - _Requirements: 9.1, 9.2_

- [x] 10. Implement Background Worker
  - [x] 10.1 Create `service/worker.py` with background task processing
    - Async function `process_job(job_id, job_store, pipeline)` that:
      - Updates job status to "processing" when picked up
      - Calls `PipelineOrchestrator.run(job_id)` 
      - Processes one job at a time per worker (sequential execution)
    - Integrate with FastAPI `BackgroundTasks` for async job dispatch from the submit endpoint
    - _Requirements: 11.1, 11.2, 11.3, 11.4_

  - [ ]* 10.2 Write unit tests for background worker
    - Test job status transitions from pending → processing → completed
    - Test exception during processing sets status to "failed"
    - _Requirements: 11.1, 11.3_

- [x] 11. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 12. Wire everything together in main.py
  - [x] 12.1 Update `service/main.py` to initialize all components on startup
    - Load `ServiceConfig.from_env()`, fail fast on missing required config
    - Initialize `JobStore`, `VideoDownloader`, `VideoUploader`, `VideoProcessor`, `VideoEmbeddingGenerator`, `S3VectorBackend`, `ResultWriter`, `PipelineOrchestrator`
    - Register routes from `service/routes.py`
    - Add request logging middleware
    - Provide app lifespan for startup validation and cleanup
    - _Requirements: 12.1, 12.2, 12.3, 13.1, 13.2, 13.3_

  - [ ]* 12.2 Write integration tests for end-to-end flow
    - Test submit task → query pending → (mock pipeline completes) → query completed returns result
    - Test submit with invalid payload returns 400
    - Test config validation fails on missing required env vars
    - _Requirements: 1.1, 10.1, 10.2, 12.3_

- [x] 13. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Service code lives in `service/` subdirectory, reusing `src/` components via imports
- All components use the existing project exception hierarchy from `src/exceptions.py` plus service-specific exceptions
- Python 3.9+ with FastAPI, httpx for async HTTP, boto3 for AWS
- Property-based tests can be added later for input validation and serialization round-trips
- Each task references specific requirement clauses for traceability
- Checkpoints ensure incremental validation at logical breakpoints
