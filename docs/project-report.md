# Video Analysis Service 工程报告

## 1. 项目概述

Video Analysis Service 是一个从主项目（bedrock-video）中剥离出来的独立异步视频分析微服务。基于 FastAPI 构建，对外暴露两个 REST API 端点，提供视频语义检索能力。

核心功能：接收视频 URL 列表和自然语言查询 prompt，自动完成视频下载、S3 上传、分段、Amazon Nova MME 向量化、S3 Vectors 语义检索，并将结果写入 S3。客户端通过 job_id 轮询获取最终结果。

## 2. 从主项目剥离的过程

### 2.1 剥离策略

采用"本地副本"策略，将主项目 `src/` 下的核心组件复制到 `service/core/` 目录，使子服务可以完全独立部署，无需依赖主项目的 `src/` 或 `config/` 目录。

### 2.2 复用的核心组件

以下组件从主项目中复制为本地副本，放置在 `core/` 目录下：

| 组件 | 主项目来源 | 本地副本 | 用途 |
|------|-----------|---------|------|
| VideoProcessor | `src/video_processor.py` | `core/video_processor.py` | 视频验证、分段、元信息提取 |
| VideoEmbeddingGenerator | `src/video_embedding_generator.py` | `core/video_embedding_generator.py` | Nova MME 嵌入向量生成 |
| S3VectorBackend | `src/backends/s3_vector_backend.py` | `core/s3_vector_backend.py` | S3 Vectors 向量存储和查询 |
| VectorStore | `src/vector_store_abc.py` | `core/vector_store_abc.py` | 向量存储抽象基类 |
| 数据模型 | `src/models.py` | `core/models.py` | ContentType、VideoSegment、EmbeddingMetadata、QueryResult |
| 异常体系 | `src/exceptions.py` | `core/exceptions.py` | 完整的异常层次结构 |
| 配置 | `config/config.py` | `core/config.py` | AWSConfig、EmbeddingConfig、VideoProcessingConfig |

### 2.3 新增的服务层组件

剥离后新增了以下组件，构成完整的微服务：

| 组件 | 文件 | 职责 |
|------|------|------|
| ServiceConfig | `config.py` | 服务运行时配置，从环境变量加载 |
| VideoDownloader | `video_downloader.py` | 从阿里云 OSS URL 下载视频，支持重试 |
| VideoUploader | `video_uploader.py` | 上传视频至 AWS S3，支持重试 |
| JobStore | `job_store.py` | 内存任务状态存储，asyncio.Lock 保证并发安全 |
| PipelineOrchestrator | `pipeline.py` | 流水线编排器，协调完整的异步处理流程 |
| ResultWriter | `result_writer.py` | 检索结果序列化为 JSON 并写入 S3 |
| Worker | `worker.py` | 后台任务处理，与 FastAPI BackgroundTasks 集成 |
| Routes | `routes.py` | REST API 路由定义 |
| App Factory | `main.py` | FastAPI 应用工厂、生命周期管理、中间件 |

### 2.4 import 路径处理

所有内部 import 统一使用 `service.*` 前缀。核心组件的 import 路径从主项目的 `src.*` 改为 `service.core.*`。`requirements.txt` 通过 `-r ../requirements.txt` 引用主项目依赖，迁移到独立工程时需替换为完整的依赖列表。

## 3. 系统架构

### 3.1 请求处理流程

```
客户端 → POST /api/v1/analyze → routes.py → JobStore (创建 pending 任务)
                                           → BackgroundTasks (入队)
                                           → worker.py → pipeline.py
                                                          ├── 1. 去重检查 (S3 Vectors index 是否存在)
                                                          ├── 2. 下载视频 (OSS → 本地临时目录)
                                                          ├── 3. 上传 S3 (videos/{missionId}/)
                                                          ├── 4. 视频分段 (VideoProcessor, 默认15秒)
                                                          ├── 5. 向量化 + 存储 (Nova MME → S3 Vectors)
                                                          ├── 6. 语义检索 (prompt → text embedding → query)
                                                          └── 7. 写入结果 (results/{job_id}/result.json)

客户端 → GET /api/v1/jobs/{job_id} → routes.py → JobStore (查询状态)
                                                → S3 (读取结果 JSON)
```

### 3.2 任务状态机

```
pending → processing → completed
                    ↘ failed

processing 子阶段（顺序流转）：
  downloading → uploading → segmenting → vectorizing → retrieving → writing_results
```

当 missionId 已有向量数据时，跳过 downloading ~ vectorizing，直接进入 retrieving。

### 3.3 去重机制

以 missionId 作为 S3 Vectors 的 index name（格式：`mission_{missionId}`）。Pipeline 启动时检查该 index 是否已存在向量数据，若存在则跳过下载/上传/分段/向量化，直接执行语义检索。这使得对同一组视频的重复查询可以快速完成。

## 4. API 接口

### POST /api/v1/analyze

提交视频分析任务，2 秒内返回 job_id。

请求体：
```json
{
  "missionId": "176237370519759",
  "videoList": ["https://oss.example.com/video1.mp4"],
  "prompt": "请帮忙分析出本次无人机炸机原因？"
}
```

校验规则：missionId 非空、videoList 非空数组、prompt 非空。不满足返回 HTTP 400。

### GET /api/v1/jobs/{job_id}

查询任务状态。completed 时返回结果 JSON，pending/processing 返回当前阶段，failed 返回错误信息，job_id 不存在返回 HTTP 404。

## 5. 外部依赖

| 服务 | 用途 | SDK |
|------|------|-----|
| 阿里云 OSS | 视频源文件下载 | httpx (HTTP GET) |
| AWS S3 | 视频存储 + 结果 JSON 输出 | boto3 |
| AWS S3 Vectors | 向量存储和语义检索 | boto3 (s3vectors client) |
| AWS Bedrock | Nova 2 MME 嵌入向量生成 | boto3 (bedrock-runtime) |

## 6. 配置管理

### 必需环境变量

| 变量 | 说明 |
|------|------|
| `AWS_REGION` | AWS 区域 |
| `AWS_S3_VIDEOS_BUCKET` | S3 存储桶（视频 + 结果） |
| `AWS_S3_VECTORS_BUCKET` | S3 Vectors 存储桶 |

### 可选环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `SERVICE_PORT` | 8000 | 服务端口 |
| `SEGMENT_DURATION` | 15 | 视频分段时长（秒） |
| `EMBEDDING_DIM` | 1024 | 向量维度 |
| `MAX_CONCURRENT_CALLS` | 5 | Bedrock API 最大并发数 |
| `TOP_K_RESULTS` | 10 | 检索返回 top-k 数 |

AWS 凭证支持三种方式：Access Key、CLI Profile、IAM Role。

缺少必需配置时服务 fail fast，拒绝启动并输出明确的错误日志。

## 7. 异常体系

```
VideoAnalysisError (基类，来自 core)
├── UnsupportedFormatError        # 不支持的视频格式
├── VideoProcessingError          # 视频处理失败
├── BedrockAPIError               # Bedrock API 调用失败
├── ConfigurationError            # 配置错误
│   └── ServiceConfigError        # 服务层配置错误 (新增)
├── VectorStoreError              # 向量存储错误
│   ├── VectorStoreDimensionError # 向量维度不匹配
│   ├── VectorStoreBackendError   # 后端操作错误
│   └── VectorStoreConnectionError# 连接错误
├── DownloadError                 # 视频下载失败 (新增)
├── UploadError                   # S3 上传失败 (新增)
└── JobNotFoundError              # 任务不存在 (新增)
```

服务层新增的 4 个异常类（标记"新增"）继承自核心异常体系，保持了统一的错误处理风格。

## 8. 重试策略

所有可重试操作（视频下载、S3 上传、Bedrock API 调用）统一采用：
- 最大重试次数：3
- 基础延迟：1 秒
- 退避因子：2（指数退避）
- 可重试错误：网络错误、超时、HTTP 5xx、API 限流
- 不可重试错误：认证失败、参数校验错误（立即抛出）

## 9. 测试现状

### 单元测试

共 83 个单元测试，全部使用 mock，无需 AWS 凭证即可运行。覆盖范围：

| 测试文件 | 覆盖组件 |
|---------|---------|
| test_config.py | ServiceConfig 加载和校验 |
| test_core_config.py | AWSConfig / EmbeddingConfig |
| test_core_exceptions.py | 核心异常层次 |
| test_core_models.py | 核心数据模型 |
| test_exceptions.py | 服务层异常 |
| test_job_store.py | JobStore CRUD 和状态流转 |
| test_models.py | Pydantic API 模型校验 |
| test_pipeline.py | PipelineOrchestrator 编排逻辑 |
| test_result_writer.py | ResultWriter 序列化和 S3 写入 |
| test_routes.py | API 路由端点 |
| test_video_downloader.py | 下载重试逻辑 |
| test_video_uploader.py | S3 上传操作 |
| test_worker.py | 后台任务处理 |

### 待补充

- 集成测试：端到端 API 流程（submit → poll → result），需要真实或 mock 的 AWS 环境
- Property-based 测试：design.md 中规划了 19 个 correctness properties，尚未实现
- 性能测试：大视频文件、高并发场景

## 10. S3 数据布局

```
s3://{bucket}/
  videos/{missionId}/           # 上传的视频文件
    video_001.mp4
    video_002.mp4
  results/{job_id}/             # 分析结果
    result.json

S3 Vectors Bucket: {s3_vector_bucket}
  Index: "mission_{missionId}"  # 每个 mission 一个独立 index
    vector_0: {embedding: float32[1024], metadata: {...}}
    vector_1: ...
```

## 11. 部署方式

开发模式：
```bash
uvicorn service.main:create_app --factory --host 0.0.0.0 --port 8000 --reload
```

生产模式：
```bash
gunicorn service.main:create_app --factory -w 4 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000
```

注意：启动命令需要在 `service/` 的上层目录执行，因为 Python 包名为 `service`。

## 12. 迁移到独立工程的注意事项

1. `requirements.txt` 当前通过 `-r ../requirements.txt` 引用主项目依赖，独立部署时需替换为完整依赖列表
2. 所有 import 使用 `service.*` 前缀，重命名包需全局替换
3. `core/` 目录包含所有核心组件的本地副本，已无外部依赖
4. 需要在新工程根目录配置 `pytest.ini`（asyncio_mode = strict）
