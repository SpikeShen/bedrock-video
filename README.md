# Video Analysis Service

异步视频分析微服务，基于 FastAPI 构建，提供视频语义检索能力。

接收视频 URL 列表和查询 prompt，自动完成视频下载、S3 上传、分段、Nova MME 向量化、S3 Vectors 语义检索，并将结果写入 S3。

## 架构概览

```
客户端 → POST /api/v1/analyze → routes.py → JobStore (创建任务)
                                           → BackgroundTasks (入队)
                                           → worker.py → pipeline.py
                                                          ├── 1. 去重检查 (S3 Vectors)
                                                          ├── 2. 下载视频 (video_downloader)
                                                          ├── 3. 上传 S3 (video_uploader)
                                                          ├── 4. 视频分段 (core/video_processor + ffmpeg)
                                                          ├── 5. 向量化 (core/video_embedding_generator)
                                                          ├── 6. 语义检索 (core/s3_vector_backend)
                                                          ├── 7. Nova 2 视频理解 (Converse API)
                                                          └── 8. 写入结果 (result_writer → S3)

客户端 → GET /api/v1/jobs/{job_id} → routes.py → JobStore (查询状态)
                                                → S3 (读取结果 JSON)
```

当 missionId 已有向量数据时，跳过步骤 2-5，直接进入语义检索。

步骤 7 取检索结果中相似度最高的 3 个片段，逐个发送给 Nova 2 Lite 进行视频理解分析，最后汇总生成自然语言结论，写入结果 JSON 的 `analysis` 字段。

## 目录结构

```
├── core/                            # 核心组件
│   ├── config.py                    #   AWSConfig / EmbeddingConfig / VideoProcessingConfig
│   ├── exceptions.py                #   异常层次结构
│   ├── models.py                    #   ContentType / VideoSegment / EmbeddingMetadata / QueryResult
│   ├── s3_vector_backend.py         #   S3 Vectors 后端实现
│   ├── vector_store_abc.py          #   向量存储抽象基类
│   ├── video_embedding_generator.py #   Nova MME 嵌入向量生成器
│   └── video_processor.py           #   视频验证、分段、元信息提取
├── tests/                           # 单元测试（83 个，全部 mock，无需 AWS）
├── config.py                        # ServiceConfig（服务运行时配置）
├── exceptions.py                    # 服务层异常（DownloadError / UploadError 等）
├── job_store.py                     # 内存任务状态存储（asyncio.Lock）
├── main.py                          # FastAPI 应用工厂 + 生命周期管理
├── models.py                        # API 请求/响应模型 (Pydantic) + 内部 dataclass
├── pipeline.py                      # 流水线编排器（核心业务逻辑）
├── result_writer.py                 # 结果 JSON 写入 S3
├── routes.py                        # REST API 路由定义
├── video_downloader.py              # 视频下载器（支持重试）
├── video_uploader.py                # 视频上传器（S3，支持重试）
├── worker.py                        # 后台任务 Worker
└── pyproject.toml                   # 包配置与依赖管理
```

## 快速开始

### 1. 环境准备

```bash
# 系统依赖：需要 ffmpeg（视频分段用）
# macOS: brew install ffmpeg
# Ubuntu/Debian: sudo apt install ffmpeg
# Amazon Linux: sudo yum install ffmpeg

python3 -m venv venv
source venv/bin/activate
pip install -e .
```

### 2. 配置环境变量

创建 `.env` 文件（或直接 export）：

```bash
# 必需
AWS_REGION=us-east-1
AWS_S3_VIDEOS_BUCKET=your-s3-bucket        # 视频存储 + 结果输出
AWS_S3_VECTORS_BUCKET=your-vector-bucket   # S3 Vectors 向量存储

# AWS 认证（三选一）
AWS_ACCESS_KEY_ID=your-key
AWS_SECRET_ACCESS_KEY=your-secret
# 或 AWS_PROFILE=your-profile
# 或 IAM Role（EC2/ECS 部署时无需配置）

# 可选
SERVICE_PORT=8000                     # 服务端口，默认 8000
SEGMENT_DURATION=15                   # 视频分段时长（秒），默认 15
EMBEDDING_DIM=1024                    # 向量维度，默认 1024
MAX_CONCURRENT_CALLS=5                # 最大并发 API 调用数，默认 5
TOP_K_RESULTS=10                      # 检索返回 top-k 结果数，默认 10
```

### 3. 启动服务

```bash
# 加载环境变量并启动
set -a && source .env && set +a

# 开发模式
uvicorn service.main:create_app --factory --host 0.0.0.0 --port 8000 --reload

# 生产模式
gunicorn service.main:create_app --factory -w 4 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000
```

### 4. 运行测试

```bash
# 全部单元测试（无需 AWS 凭证）
pytest tests/ -v

# 带覆盖率
pytest tests/ --cov=service --cov-report=term-missing
```

## API 接口

### POST /api/v1/analyze

提交视频分析任务，立即返回 job_id。

**请求体：**
```json
{
  "missionId": "176237370519759",
  "videoList": [
    "https://oss.example.com/video1.mp4",
    "https://oss.example.com/video2.mp4"
  ],
  "prompt": "请帮忙分析出本次无人机炸机原因？是否碰撞电线杆等"
}
```

**响应：**
```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000"
}
```

**错误响应（400）：** missionId 为空、videoList 为空、prompt 为空时返回。

### GET /api/v1/jobs/{job_id}

查询任务状态和结果。

**处理中：**
```json
{
  "job_id": "550e8400-...",
  "status": "processing",
  "message": "Job is processing (stage: vectorizing)"
}
```

**已完成：**
```json
{
  "job_id": "550e8400-...",
  "status": "completed",
  "message": "Job completed successfully",
  "result": {
    "job_id": "550e8400-...",
    "missionId": "176237370519759",
    "prompt": "请帮忙分析出本次无人机炸机原因？是否碰撞电线杆等",
    "results": [
      {
        "video_url": "s3://bucket/videos/176237370519759/segments/video1_seg_0003.mp4",
        "segment_index": 3,
        "start_time": 45.0,
        "end_time": 60.0,
        "similarity_score": 0.92
      }
    ],
    "total_results": 10,
    "completed_at": "2026-02-27T11:43:48.099918+00:00",
    "analysis": "综合视频分析，无人机的爆炸更可能是由内部故障引起的..."
  }
}
```

**失败：** 返回 status "failed" 和 error message。

**不存在：** 返回 HTTP 404。

## 任务状态流转

```
pending → processing → completed
                    ↘ failed

processing 子阶段：
  downloading → uploading → segmenting → vectorizing → retrieving → analyzing → writing_results
```

## AWS 依赖

| 服务 | 用途 | 必需权限 |
|------|------|----------|
| Amazon Bedrock | Nova 2 MME 嵌入向量生成 | `bedrock:InvokeModel` |
| Amazon Bedrock | Nova 2 Lite 视频理解分析 (Converse API) | `bedrock:InvokeModel` |
| Amazon S3 | 视频存储 + 结果 JSON 输出 | `s3:PutObject`, `s3:GetObject` |
| Amazon S3 Vectors | 向量存储和语义检索 | S3 Vectors API 权限 |

## S3 数据布局

```
s3://{bucket}/
  videos/{missionId}/              # 原始视频
  videos/{missionId}/segments/     # 分段视频
  results/{job_id}/result.json     # 分析结果

S3 Vectors: {vector_bucket}
  Index: "mission-{missionId}"     # 每个 mission 一个独立 index
```
