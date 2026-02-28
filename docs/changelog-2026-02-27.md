# 变更记录 2026-02-27

## 新增功能：Nova 2 视频理解分析

在语义检索和结果写入之间新增分析阶段，取检索结果中相似度最高的 3 个视频片段，逐个发送给 Amazon Nova 2 Lite（`us.amazon.nova-2-lite-v1:0`）通过 Converse API 进行视频理解，最后汇总生成自然语言分析结论。

### 涉及文件

- `pipeline.py`：`run()` 新增 Step 7（analyzing），新增 `_analyze_top_segments()` 方法
- `result_writer.py`：`write_results()` 新增可选参数 `analysis`，非空时写入结果 JSON
- `job_store.py`：`VALID_STATUSES` 新增 `"analyzing"` 状态

### 实现细节

- Nova 2 Lite 限制每次请求仅支持 1 个视频输入，因此采用逐个片段分析 + 文本汇总的策略
- 单片段时直接返回分析结果，多片段时额外调用一次 Nova 2 Lite 做文本汇总
- 分析失败为非致命错误（返回 None），不影响主流程完成

## 集成测试验证

使用 missionId `176237370519759` 完成端到端测试：
- 去重机制正常（已有向量数据时跳过下载/上传/分段/向量化）
- 3 个片段逐个分析耗时约 28 秒，汇总约 7 秒
- 最终结论写入结果 JSON 的 `analysis` 字段，内容符合预期

## README 更新

- 架构图补充 Nova 2 视频理解步骤（Step 7）和 ffmpeg 标注
- 任务状态流转补充 `analyzing` 子阶段
- 已完成响应示例补充 `analysis` 字段
- AWS 依赖表补充 Nova 2 Lite 视频理解分析
- 环境准备补充 ffmpeg 系统依赖安装说明
- 启动命令补充 `.env` 加载步骤

## 清理

- 删除 `requirements.txt`（遗留的 `-r ../requirements.txt` 引用主项目，独立部署会报错；依赖已由 `pyproject.toml` 管理）
