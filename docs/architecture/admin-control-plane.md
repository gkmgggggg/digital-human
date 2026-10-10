# Admin 控制面架构

> 状态：当前实现  
> 最后复核：2026-09-02  
> 关联决策：[ADR-0005](decisions/0005-admin-control-plane-in-app.md)

## 目标与边界

Admin 是数字人系统的控制面，负责资源、默认绑定、人设版本、会话查询、处理任务和审计。
它与实时对话数据面共享 `services/app` 进程，但必须保持以下隔离：

- Admin HTTP 查询、SQLite 写入和文件 I/O 不进入 PCM/H.264 媒体队列。
- 实时链路不等待管理库写入；记录使用有界异步队列，超载时丢弃可观测记录并告警，
  不阻塞会话。
- Admin 不承载麦克风、TTS PCM 或渲染帧，也不与对话客户端共享 React 状态。

## 组件与数据流

```mermaid
flowchart LR
    O["Admin 浏览器<br/>React + TanStack Query"]
    C["对话浏览器<br/>控制 WS + WebRTC"]

    subgraph APP["services/app · FastAPI"]
        API["/api/admin<br/>鉴权与管理 API"]
        RT["会话状态与流式编排"]
        REC["有界异步记录器"]
        STATIC["/admin<br/>SPA 托管"]
        PROFILE["默认资源与人设快照解析"]
        AVATAR_JOB["形象预处理 worker"]
        VOICE_JOB["音色注册 worker"]
        DEBUG["/api/admin/debug<br/>服务自测 · SSE"]
    end
    RENDER["MuseTalk render<br/>:19004"]
    FLASH["FlashHead render<br/>:19005"]

    O --> STATIC
    O -- "Cookie + CSRF" --> API
    C <--> RT
    RT -- "put_nowait 事件" --> REC
    PROFILE --> RT
    API --> DB[(SQLite 元数据)]
    REC --> DB
    PROFILE --> DB
    API --> FS[(本地资产目录)]
    API --> AVATAR_JOB
    API --> VOICE_JOB
    AVATAR_JOB -- "MuseTalk 素材" --> RENDER
    VOICE_JOB -- "参考音频 + 可选文本" --> TTS["CosyVoice TTS<br/>:19003"]
    AVATAR_JOB -- "FlashHead 参考图" --> FLASH
    O -- "SSE 事件与 base64 媒体" --> DEBUG
    DEBUG -- "复用编排层的推理客户端" --> RT
    DEBUG --> RENDER
    DEBUG --> FLASH
    DEBUG --> TTS
```

Admin API 和对话 API 同源部署。生产由 FastAPI 托管 `web/admin/dist`；开发时 Admin
使用独立 Vite 端口 `5274`，将 `/api` 代理到 app。

服务自测通路对四个推理服务各跑一次真实推理，复用编排层持有的同一批推理客户端与同一份
配置 —— 自测跑的就是生产在跑的东西，因此不会出现「自测通过但线上不通」。
它走 SSE 而非新开 WebSocket，以复用既有的 Cookie + CSRF 鉴权面；
取舍见 [ADR-0008](decisions/0008-admin-debug-sse.md)，接口见
[后端接口参考 §3.3](../backend/api-reference.md)。

形象资源保存 `render_backend`。形象处理 worker 与新会话都使用该字段选择独立 render
endpoint；会话启动后使用快照值，不跟随后台修改。两个 render 实例共享协议但不共享 Python
环境、模型状态、并发信号量或故障域，详见 [ADR-0006](decisions/0006-isolated-render-backends.md)。

## 持久化模型

SQLite 保存元数据，资产文件保存在可配置本地目录。两者都必须位于仓库外持久化路径，
并作为同一备份单元。

| 数据类别 | 主要内容 | 生命周期 |
|---|---|---|
| 管理员会话 | token 摘要、CSRF token、到期时间 | 默认 8 小时，到期清理 |
| 资源与默认绑定 | 形象、音色、知识库、文档、处理状态 | 软删除后按保留期清理 |
| 人设版本 | system prompt、欢迎语、发布状态 | 版本化保留 |
| 会话历史 | 资源/人设版本快照、文本轮次、错误、阶段时间点 | 默认 30 天 |
| 处理任务 | 资源、状态、错误码和原因 | 跟随资源 |
| 审计日志 | 操作者、动作、对象、结果、request ID | 默认 180 天 |

表结构由 Alembic 迁移管理。部署流程必须先执行 `alembic upgrade head`，再启动 app。

## 鉴权与请求安全

1. 管理员用户名、Argon2 密码哈希和会话密钥由 `DH_` 环境变量注入。
2. 缺少任一配置时 Admin 登录返回 `ADMIN_NOT_CONFIGURED`，对话链路继续运行。
3. 登录成功后服务端保存随机会话，浏览器只持有 `HttpOnly` + `SameSite=Strict` Cookie。
4. 写请求同时校验 Cookie 和 CSRF token；登录失败按用户名和来源地址限流。
5. 预览和下载经鉴权 API 输出，禁止直接暴露资产目录。

生产必须使用 HTTPS 并开启 Secure Cookie。系统不提供默认管理员密码，当前也不实现
多角色 RBAC。

## 资源与任务状态

上传资源使用服务端 UUID 命名，流式写入并校验扩展名、MIME、大小和 SHA-256。原始文件名
不参与最终路径，避免路径穿越。

```text
avatar uploaded -> processing -> ready / failed
voice uploaded -> processing -> ready / failed
knowledge uploaded -> blocked / PROCESSOR_NOT_CONFIGURED
processing -> failed
ready <-> disabled
any active state -> soft deleted -> retention cleanup
```

形象上传后由 app 的单 worker 根据 `render_backend` 异步流式提交给对应 render 实例。
MuseTalk 生成 v1.5 特征、遮罩和基础帧；FlashHead 原子保存参考图与 manifest。对应产物完整
后回写 `ready`，失败则回写稳定错误码和原因。
音色上传后由独立单 worker 流式提交到 tts-svc；参考文本存在时走 zero-shot，留空时走
cross-lingual。tts-svc 原子持久化音频和注册表后，app 才将资源回写为 `ready`；失败回写
`failed/VOICE_REGISTRATION_FAILED`。知识库索引尚未接入，仍保持
`blocked / PROCESSOR_NOT_CONFIGURED`。只有已启用且
`ready` 的资源可设为默认值。默认绑定资源在更换绑定前不可停用或删除；形象图片和视频通过
鉴权资产端点在 Admin 内预览。

## 新会话快照与历史记录

`session.start` 省略资源 ID 时，app 从默认绑定中解析形象、音色和知识库，并复制
当前已发布人设的 prompt 和欢迎语到会话对象。后续修改默认值或发布新人设不影响运行中会话。

实时链路通过 `put_nowait` 发送以下记录：会话状态、最终用户文本、完整或被打断的助手文本、
错误、结束原因和阶段时间点。不保存 ASR partial、LLM token 流、PCM、H.264 或原始麦克风数据。

阶段时间点在事件发生时采集 UTC 与相对会话起点的单调时间 `elapsed_ms`，再通过记录器
异步落库，耗时不包含记录器排队。单调时间只在同一会话内比较，app 重启后不恢复原会话。
旧事件的 `elapsed_ms` 为 null，不反推耗时。缺失或负向时间差同样留空。

详情按 utteranceId 关联问答与阶段指标。语音累计从明确关联的 `vad_end` 开始，文本从
`input_received`、欢迎语从 `welcome_started` 开始。ASR 流的能量 VAD 与最终断句来源不同，
仅单一已闭合 VAD 区间可关联后续 final；多区间、缺少 start/end 或 final 先到时，累计起点
及 ASR 等待不推断。识别完成后重置输入计时。LLM、分句与 TTS 仍完全流式执行。

render 在本轮首音频到达后，通过同 PTS 的首个视频帧标记口型首帧，排除待机及配置帧；
记录只允许当前有效发言代际写入。发言结束、打断、失败或关闭释放计时状态。指标是 app
观测到的等待，包含链路缓冲、传输与调度，不等于 GPU 纯推理耗时、浏览器端到端延迟或
唇音同步精度。总览维持现有字段，以 `input_final` 为起点，仅统计有效单调时间样本。
`speaking_started` 只表示合成启动，发生在 TTS 请求之前。

## 故障与降级边界

- SQLite 或记录器故障：记录可缺失并告警，已建立的实时会话不应因记录失败中断。
- 某个下游健康探测失败：总览仍返回其他服务状态；探测并行、短超时并短期缓存。
- Admin 未配置或静态构建缺失：对话 API 和媒体链路仍可独立运行。
- app 重启：启动时将未正常结束的历史会话标记为 `abandoned`，然后执行保留期清理。
- 服务自测占用真实推理容量：渲染自测设单并发信号量，第二个请求返回 409；
  响应的 `meta` 回显当前真实会话数，供判断首帧指标是否被 GPU 争抢污染。
  自测的会话 id 使用 `dbg_` 前缀，与真实会话的 `s_` 隔离，其 abort 不可能打到线上会话。
  四个自测端点都写审计。管理页断开连接会触发后端的取消路径，渲染会话在被 shield 的
  收尾里关闭 —— 不 shield 的话 ASGI 断开会让收尾的第一个 await 立刻再次被取消，GPU 会被占死。

## 部署与扩展限制

当前架构面向单管理员、单 app 节点。SQLite 数据库和本地资产目录不支持多节点自动共享；
如需水平扩展，必须在新 ADR 中定义共享数据库、对象存储、分布式会话和任务队列，不能直接
将多个 app 指向各自本地数据。
