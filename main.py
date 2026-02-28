"""
Video Analysis Service 主入口

FastAPI 应用工厂，包含生命周期管理、组件初始化、CORS 中间件和请求日志。
"""

import logging
import uuid
from contextlib import asynccontextmanager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

import boto3
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .core.config import AWSConfig, EmbeddingConfig
from .config import ServiceConfig
from .job_store import JobStore
from .pipeline import PipelineOrchestrator
from .result_writer import ResultWriter
from .routes import router, set_process_job_fn
from .video_downloader import VideoDownloader
from .video_uploader import VideoUploader
from .worker import create_process_job_fn
from .core.s3_vector_backend import S3VectorBackend
from .core.video_embedding_generator import VideoEmbeddingGenerator
from .core.video_processor import VideoProcessor

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理

    启动时加载配置并初始化所有组件，关闭时清理资源。
    配置缺失时 fail fast，抛出 ConfigurationError 阻止启动。
    """
    # Startup
    logger.info("Video Analysis Service starting up")

    try:
        # 1. Load configuration — fail fast on missing required config
        config = ServiceConfig.from_env()
        logger.info(
            "Configuration loaded: region=%s, bucket=%s, vector_bucket=%s",
            config.aws_region, config.s3_bucket, config.s3_vector_bucket,
        )

        # 2. Create boto3 S3 client
        s3_client = boto3.client("s3", region_name=config.aws_region)

        # 3. Initialize components
        job_store = JobStore()
        downloader = VideoDownloader()
        uploader = VideoUploader(s3_client, config.s3_bucket)
        processor = VideoProcessor(segment_duration=config.segment_duration)

        embedding_generator = VideoEmbeddingGenerator(
            aws_config=AWSConfig.from_env(),
            embedding_config=EmbeddingConfig(
                embedding_dim=config.embedding_dim,
                max_concurrent_calls=config.max_concurrent_calls,
            ),
        )

        # Default backend — pipeline creates per-mission backends internally
        vector_backend = S3VectorBackend(
            vector_bucket_name=config.s3_vector_bucket,
            region=config.aws_region,
            dimension=config.embedding_dim,
        )

        result_writer = ResultWriter(s3_client, config.s3_bucket)

        # 4. Initialize pipeline orchestrator
        pipeline = PipelineOrchestrator(
            config=config,
            downloader=downloader,
            uploader=uploader,
            processor=processor,
            embedding_generator=embedding_generator,
            vector_backend=vector_backend,
            job_store=job_store,
            result_writer=result_writer,
        )

        # 5. Wire background worker to routes
        process_job_fn = create_process_job_fn(pipeline)
        set_process_job_fn(process_job_fn)

        # 6. Store shared state for routes to access
        app.state.job_store = job_store
        app.state.s3_client = s3_client
        app.state.s3_bucket = config.s3_bucket

        logger.info("All components initialized successfully")

    except Exception:
        logger.exception("Failed to initialize service — aborting startup")
        raise

    yield

    # Shutdown
    logger.info("Video Analysis Service shutting down")


def create_app() -> FastAPI:
    """创建 FastAPI 应用实例

    配置生命周期管理、路由注册、CORS 中间件和请求日志中间件。

    Returns:
        FastAPI: 配置完成的应用实例
    """
    app = FastAPI(
        title="Video Analysis Service",
        description="异步视频分析服务，提供视频语义检索能力",
        version="1.0.0",
        lifespan=lifespan,
    )

    # Register API routes
    app.include_router(router)

    # CORS middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next) -> Response:
        """请求日志中间件

        为每个请求生成唯一 request_id，记录请求和响应信息。
        捕获未处理异常并返回 HTTP 500。
        """
        request_id = str(uuid.uuid4())
        request.state.request_id = request_id

        logger.info(
            "Request received: request_id=%s method=%s path=%s",
            request_id, request.method, request.url.path,
        )

        try:
            response = await call_next(request)
            logger.info(
                "Response sent: request_id=%s method=%s path=%s status_code=%d",
                request_id, request.method, request.url.path, response.status_code,
            )
            return response
        except Exception:
            logger.exception(
                "Unhandled exception: request_id=%s method=%s path=%s",
                request_id, request.method, request.url.path,
            )
            return JSONResponse(
                status_code=500,
                content={"detail": "Internal server error"},
            )

    return app
