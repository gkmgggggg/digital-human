# CLAUDE.md

本文件供 Claude Code 在本仓库工作时使用，与 `AGENTS.md` 保持同一套约定；两者冲突时以本文件为准，跨代理通用规范仍以 `AGENTS.md` 为参考。

## 项目目标

全私有化部署的实时对话数字人系统。核心链路：

`浏览器音频 → ASR → LLM → 流式分句 → TTS → 口型渲染 → 浏览器播放`

优先级依次为：低延迟、可打断、音画同步、私有化。全链路必须保持流式，不要为简化代码而等待上游完整输出。

## 仓库结构

| 路径 | 职责 |
|---|---|
| `services/app/` | Python 3.11 + FastAPI + asyncio + aiortc 主后端：控制网关、会话状态、流水线编排、WebRTC 媒体转发、admin API |
| `services/asr-svc/` | ASR 推理服务（`dh_asr`），PCM 流入、识别结果与 VAD 流出 |
| `services/tts-svc/` | TTS 推理服务（`dh_tts`），CosyVoice2 后端，24kHz PCM 流出 |
| `services/render-svc/` | 口型渲染服务（`dh_render`），MuseTalk 与 FlashHead 双后端，输出编码媒体帧 |
| `services/llm-svc/` | 仅有部署说明，推理由外部 OpenAI 兼容端点提供 |
| `web/client/` | React 19 + TS + Vite 对话客户端（Web Audio + WebCodecs） |
| `web/admin/` | React 19 + TS + Vite 管理后台，生产时由 app 在 `/admin/` 同源托管 |
| `web/packages/shared/` | 前端共享协议类型、framing 与传输抽象（`@dh/shared`） |
| `shared/schemas/` | 控制 WebSocket、WebRTC 媒体帧和内部推理 HTTP 协议的权威契约 |
| `docs/` | 长期权威文档，入口 `docs/index.md` |
| `plans/` | 迭代计划与临时方案，不代表当前实现 |
| `tests/` | 验证口径入口，可执行测试位置以 `tests/index.md` 为准 |
| `deploy/` | systemd 单元与环境示例；`assets/` 存放提示词与素材占位 |

开始修改前先读与任务直接相关的 README、协议和测试，不要仅凭规划文档推断现状。

## 常用命令

后端（每个 Python 服务各自独立，均用 uv）：

```bash
cd services/app          # 或 asr-svc / tts-svc / render-svc
uv sync --extra dev
uv run pytest
uv run pytest tests/test_fsm.py -q
uv run ruff check .
uv run uvicorn dh_app.main:app --reload --port 18080
```

前端（pnpm workspace，在 `web/` 下执行）：

```bash
pnpm install
pnpm dev          # 对话客户端 http://localhost:5273/
pnpm dev:admin    # 管理后台 http://localhost:5274/admin/
pnpm typecheck
pnpm build
pnpm --filter client test    # vitest
pnpm --filter admin test
```

`web/` 根声明了 `lint`，但子包未配置对应脚本，`pnpm lint` 目前不是可用门禁。

## 修改原则

### 后端

- 全异步 I/O；请求、流读取、队列和取消路径中不得引入阻塞调用。
- 会话状态只由 `services/app/src/dh_app/session.py` 与 `pipeline/` 编排层持有；ASR、LLM、TTS、render 一律按可重启的无状态下游处理。
- 可调参数集中在 `services/app/src/dh_app/config.py` 的 `Settings`，环境变量前缀 `DH_`；改动同步 `.env.example`、`deploy/systemd/*.env.example` 和相关 README。下游服务使用各自 `config.py` 中的 `DH_ASR_*` / `DH_TTS_*` / `DH_RENDER_*` 变量。
- 新增下游调用复用 `clients/` 中的超时、错误与流式解析模式，确保连接、响应和后台任务在成功、异常、取消三条路径上都释放。
- 打断信号优先于媒体和推理队列。涉及 `pipeline/interrupt.py`、`orchestrator.py`、`render_relay.py` 或传输队列的改动必须验证：代际隔离、下游 abort、已排期媒体清理、旧任务不再写回。
- 渲染后端通过 `Settings.render_endpoint_for(backend)` 分流 musetalk / flashhead，新增后端时同步 render-svc 的 `backend.py` 注册与配置。
- admin 相关改动注意 SQLAlchemy async + Alembic 迁移（`services/app/migrations/`）与 argon2 口令哈希，不要绕过 `admin/service.py` 直接操作会话状态。
- 保留类型注解。Ruff 配置：Python 3.11，行宽 100。

### 前端

- 控制通道与媒体通道分离：控制走 WebSocket，媒体走 WebRTC DataChannel（`audio` 可靠有序，`video` 300ms 部分可靠有序）。不要把高频媒体帧塞回控制 WebSocket。
- 音频是同步主时钟。播放器与视频渲染器保持“视频早到等待、晚到丢非关键帧追赶”的策略。
- 打断后立即停止音频排期、清空视频队列并重置解码器，不能只更新界面状态；解码器重置后必须等待关键帧再送帧。
- 实时媒体热路径避免不必要的 React 重渲染、对象分配和主线程工作；动画优先 CSS `transform`/`opacity`，保留 `prefers-reduced-motion` 支持。
- 保持视觉语义：青绿表示输入/识别通路，琥珀表示推理/合成/输出通路。`index.css` 中的 Tailwind v4 `@theme static` 不得改回 `@theme`。
- 目标浏览器为支持 WebCodecs 的 Chrome/Edge；麦克风需 HTTPS 或 localhost 安全上下文。

## 协议与跨端同步

- 控制消息以 `shared/schemas/ws-protocol.md` 为准；前端类型在 `web/packages/shared/src/types/protocol.ts`，后端处理在 `services/app/src/dh_app/api/ws.py`。改消息类型或字段时三处同步并补两端测试。
- 媒体帧为大端序 `[1B type][8B pts_us][4B length][payload]`；下行 DataChannel 帧前置 `[4B media_generation]` 用于打断代际隔离。改 framing 时同步 Python framing/transport、render-svc `framing.py`、TypeScript framing/transport 与协议文档。
- 下游服务接口以 `shared/schemas/inference-http-protocol.md` 为准。HTTP chunk 不等于业务帧边界，解析器必须支持任意拆包与粘包。
- 不要静默改变采样率（上行 16kHz、下行 24kHz）、PCM 格式、PTS 单位（微秒）、帧类型值或 abort 路径；这些都是跨进程契约。

## 文档驱动开发

- 实现前明确关联需求、设计边界和验证方式，流程见 `docs/guides/document-driven-development.md`。
- 用户行为变化同步 `docs/product/`；模块边界变化同步对应架构、前端或后端文档。
- 跨模块、长期或难以逆转的决定写入 `docs/architecture/decisions/` 的 ADR。
- 迭代拆分、待办和临时方案写入 `plans/`，不得把目标方案描述成当前事实。
- 用户可见的已发布变化写入 `docs/release-notes/`。文档、代码、配置、协议和测试在同一变更中保持一致；移动文档后更新所有仓库内引用。

## 测试要求

- 后端行为变更至少运行相关包的 pytest 与 `ruff check`；涉及会话、编排、传输、framing 或打断时运行该包完整 `uv run pytest`。
- 前端或共享 TypeScript 变更至少 `pnpm typecheck`；构建、依赖、CSS 或 Vite 配置变更再跑 `pnpm build`；改动 client/admin 逻辑时跑对应 vitest。
- 修缺陷优先补能复现的回归测试。异步测试避免依赖真实时间和真实推理服务，使用现有 fake/mock 模式。
- 不要声称运行了尚不存在的根级端到端或延迟测试（`tests/latency/`、`tests/eval/` 目前为空）。当前验证矩阵见 `tests/index.md`。若改动可能影响首帧、背压或打断延迟，在交付说明中写明风险与尚缺的实机/GPU 验证。

## 安全与仓库卫生

- 不提交密钥、内网凭据、真实用户音频、模型权重、形象视频、音色或其他大文件。
- 环境变量示例只能使用空值或无敏感性占位值。
- 工作区可能已有用户改动：修改前看 `git status`，只动任务范围内的文件，不覆盖、回滚或格式化无关改动。
- 不手工编辑锁文件（`uv.lock`、`pnpm-lock.yaml`）；依赖变更用对应包管理器更新并说明原因。

## 完成标准

交付前确认：实现与当前架构一致；跨端协议已同步；取消与资源释放路径完整；相关测试、类型检查或构建已运行；文档与配置示例反映实际行为。最终说明列出改动、验证结果，以及任何未完成的实机 / GPU / 延迟验证。
