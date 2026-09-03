# 后端架构

> 实现位置：`services/app/`  
> 技术栈：Python 3.11、FastAPI、asyncio、SQLAlchemy async、SQLite、Alembic

## 职责边界

`app` 是当前实际后端，合并承载控制 WebSocket、WebRTC 信令/媒体、会话状态、流水线编排、
媒体转发以及 Admin 控制面。Admin 共享 app 进程和部署边界，但不进入实时媒体队列；
其 SQLite、资产文件和查询负载属于控制面。
`asr-svc` 已实现 FunASR Runtime 协议网关与容器部署；`tts-svc` 已实现 CosyVoice 2
协议网关、音色在线注册和 GPU 容器部署，尚待目标 GPU 实机验收；`render-svc` 已实现持续
NVENC 流服务，并提供 MuseTalk 与 SoulX-FlashHead Lite 两个渲染后端，当前复用服务器既有
运行时并待自包含 GPU 容器及正式性能验收；`llm-svc` 主要提供 vLLM 部署说明。
所有下游必须按无状态、可取消、可重启的方式设计。

## 渲染后端路由

MuseTalk 与 FlashHead 是同一 render 协议的两个独立进程实例，分别由 `DH_RENDER_ENDPOINT`
和 `DH_FLASHHEAD_RENDER_ENDPOINT` 配置，systemd 层面互斥部署。app 按形象元数据上的
`renderBackend` 通过 `Settings.render_endpoint_for(backend)` 选择基址，这是唯一的分流点。

- 后端差异止于 render-svc 进程内：接口路径、帧类型、PTS 单位、abort 语义和浏览器媒体协议
  都不随后端变化，前端无需感知当前使用哪个后端。
- 新增渲染后端时需同步三处：`Settings` 中的端点字段与 `render_endpoint_for()`、render-svc
  的 `backend.py` 注册、以及 `deploy/systemd/` 的单元与环境示例。
- 边界与取舍见 [ADR-0006](../architecture/decisions/0006-isolated-render-backends.md)，
  MuseTalk 运行时入仓的原因见 [ADR-0007](../architecture/decisions/0007-vendor-musetalk-runtime.md)。

## 不可破坏的约束

- 全链路使用异步流式 I/O，不等待上游完整输出。
- 会话状态只由 `session.py` 和编排层持有。
- 打断优先于媒体和推理队列；代际号隔离旧任务，所有下游均需支持 abort。
- 媒体队列必须有界；拥塞时可丢 H.264 非关键帧，不丢音频、配置帧或关键帧。
- HTTP 网络 chunk 不是业务帧边界，流式解析必须支持拆包与粘包。
- 超时、异常和取消三条路径都必须释放响应、连接和后台任务。
- 可调参数进入 `config.py` 的 `Settings`，使用 `DH_` 环境变量并同步 `.env.example`。
- 实时链路只能通过有界、非阻塞记录队列写入 Admin 存储；数据库慢或管理查询不得反压媒体链路。
- Admin 默认绑定只允许已启用且 `ready` 的资源；未接入处理器的上传保持 `blocked`。

## 主要模块

| 模块 | 职责 |
|---|---|
| `api/ws.py` | 控制 WebSocket 与 WebRTC SDP 信令入口 |
| `api/admin.py` | Admin 鉴权、资源、人设、会话、任务与审计 API |
| `admin/` | SQLAlchemy 模型、SQLite 连接、管理员会话、默认解析与异步记录器 |
| `migrations/` | Alembic 结构迁移；部署前显式执行 |
| `session.py` | 会话数据与生命周期 |
| `pipeline/orchestrator.py` | 会话入口、打断、播放确认和组件生命周期协调 |
| `pipeline/runtime.py` | 会话任务、播放确认和持续 Render 流的运行时状态 |
| `pipeline/input_pipeline.py` | 麦克风 PCM→ASR/VAD 事件流 |
| `pipeline/reply_pipeline.py` | LLM→分句→TTS→Render 发言流水线 |
| `pipeline/render_relay.py` | 持续 Render 连接、媒体转发和代际切换临界区 |
| `pipeline/state.py` | 状态机变更和控制消息推送 |
| `pipeline/interrupt.py` | 打断、代际隔离与播放截断 |
| `clients/` | 下游超时、流式解析和 abort 客户端 |
| `media/` | framing、WebRTC DataChannel 传输、媒体代际和背压 |

## 接口文档

- [后端接口参考](api-reference.md)：app 的 HTTP/WebSocket/WebRTC、全部控制消息、媒体 framing，以及 ASR/LLM/TTS/render 内部流接口。
- [`shared/schemas/`](../../shared/schemas/)：跨端和跨服务的权威协议。

完整设计见[系统架构规格](../architecture/system-specification.md)，运行方式见 [`services/app/README.md`](../../services/app/README.md)。
Admin 的数据流、安全和故障边界见 [Admin 控制面架构](../architecture/admin-control-plane.md)。

## 变更检查

行为变更至少运行相关测试；涉及状态、编排、传输、framing 或打断时，在 `services/app/` 运行完整 `uv run pytest`。同时运行 `uv run ruff check .`。
