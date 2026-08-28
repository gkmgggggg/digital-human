# app 内部编排职责拆分

- 状态：completed
- 负责人：待定
- 目标版本：待定
- 关联需求：FR-401、FR-402、FR-403、FR-404、FR-604
- 关联 ADR：无

## 背景与目标

`PipelineOrchestrator` 当前同时处理 ASR 输入、LLM 流生成、分句与 TTS、持续 Render 转发、
打断、播放确认和会话资源释放。随着 RAG、内容安全和可观测性接入，继续集中在单个类中会
扩大变更影响面。

本次在 `services/app` 进程内拆分职责，保留 app 作为唯一业务状态持有者，并保持现有协议、
控制消息顺序、媒体代际、取消语义和全链路流式行为不变。

## 非目标

- 不新增微服务或网络跳转；
- 不修改浏览器或内部推理协议；
- 不改变队列容量、分句阈值、超时和错误码；
- 不引入 RAG、自动重连或新的可观测能力。

## 设计与任务拆分

- `runtime.py`：保存会话级异步任务、播放确认和 Render 流运行状态；
- `input_pipeline.py`：消费麦克风 PCM，处理 ASR/VAD 事件；
- `reply_pipeline.py`：完成 LLM 流式生成、分句、TTS 和发言结束处理；
- `render_relay.py`：管理持续 Render 连接、媒体转发和代际切换临界区；
- `state.py`：统一状态机变更与控制消息推送；
- `orchestrator.py`：保留外部入口并协调上述组件。

## 验证方案

- 运行 `services/app` 完整 pytest；
- 运行 `uv run ruff check .`；
- 重点依赖现有回归测试验证消息顺序、连续分句、打断、播放确认、ASR 触发和资源释放；
- 本次无协议和媒体算法变化，不要求新增 GPU 或浏览器实机验收。

## 风险与回滚

主要风险是拆分后任务所有权或取消顺序发生变化。通过保留原有会话任务归属、Render 先关闭、
其余任务再取消的顺序降低风险。若回归测试出现行为差异，可按模块逐项恢复到原编排实现。

## 完成条件

- `PipelineOrchestrator` 不再直接实现 ASR、回复生成和 Render 帧转发细节；
- 原有编排测试全部通过；
- 模块边界同步到长期后端文档；
- Ruff 检查通过。

## 结果与沉淀

已按计划完成进程内职责拆分，协议、配置和用户行为未改变。长期模块边界已同步到
`docs/backend/index.md`、`docs/architecture/system-specification.md` 和
`services/app/README.md`。

验证结果（2026-08-28）：

- `cd services/app && uv run pytest`：81 passed；
- `cd services/app && uv run ruff check .`：通过；
- `git diff --check`：通过；
- 测试产生一条 FastAPI TestClient 对 `httpx` 集成的上游弃用警告，不影响本次结果。
