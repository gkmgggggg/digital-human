# AGENTS.md

本文件供在本仓库中工作的编码代理使用。除非更深层目录存在自己的 `AGENTS.md`，以下约定适用于整个仓库。

## 项目目标

本项目是全私有化部署的实时对话数字人系统。核心链路为：

`浏览器音频 -> ASR -> LLM -> 流式分句 -> TTS -> 口型渲染 -> 浏览器播放`

系统优先级依次是：低延迟、可打断、音画同步、私有化。实现时必须保持全链路流式处理，不要为简化代码而等待上游完整输出。

## 当前仓库结构

- `services/app/`：当前实际后端，Python 3.11、FastAPI、asyncio；合并了承载 WebSocket 网关、会话状态、流水线编排和媒体转发的职责。
- `services/{asr,llm,tts,render}-svc/`：目前以服务契约和部署说明为主，不要假定已有完整推理实现。
- `web/client/`：React 19 + TypeScript + Vite 客户端。
- `web/packages/shared/`：前端共享协议类型和传输抽象。
- `shared/schemas/`：前后端 WebSocket、媒体帧和下游推理 HTTP 协议的权威文档。
- `docs/`：长期权威文档，入口为 `docs/index.md`；按产品、架构、前端、后端、指南和发布记录分类。
- `plans/`：迭代计划、待办和临时方案，不代表当前实现；稳定结论应沉淀回 `docs/`。
- `tests/`：跨系统测试说明、验证边界及未来测试资产；当前可执行测试位置以 `tests/index.md` 为准。
- `assets/`：提示词及素材占位。模型权重、形象视频、音色等大文件不得提交到 Git。

开始修改前先阅读与任务直接相关的 README、协议和测试，不要仅依据根 README 中的规划目录推断现状。

## 文档驱动开发

- 功能实现前先明确关联需求、设计边界和验证方式。流程见 `docs/guides/document-driven-development.md`。
- 用户行为变化同步 `docs/product/`；模块边界变化同步相应架构、前端或后端文档。
- 跨模块、长期或难以逆转的决定使用 `docs/architecture/decisions/` 中的 ADR 模板记录。
- 实现中的迭代拆分、待办和临时方案写入 `plans/`，不得把目标方案描述成当前事实。
- 用户可见的已发布变化写入 `docs/release-notes/`；未发布内容只保留在计划中。
- 文档、代码、配置、协议和测试应在同一变更中保持一致；移动文档后检查并更新所有仓库内引用。

## 常用命令

后端命令在 `services/app/` 下执行：

```bash
uv sync --extra dev
uv run pytest
uv run pytest tests/test_fsm.py -q
uv run ruff check .
uv run uvicorn dh_app.main:app --reload --port 18080
```

前端命令在 `web/` 下执行：

```bash
pnpm install
pnpm dev
pnpm typecheck
pnpm build
```

`web/` 根脚本目前声明了 `lint`，但子包未配置对应脚本；不要把 `pnpm lint` 当作可用的必过检查，除非同时补齐配置。

## 修改原则

### 后端

- 使用异步 I/O；请求、流读取、队列和取消路径中不得加入阻塞调用。
- 会话状态只能由 `services/app/src/dh_app/session.py` 及编排层持有。ASR、LLM、TTS、render 按可重启的无状态下游处理。
- 可调参数集中放在 `config.py` 的 `Settings` 中，并使用 `DH_` 环境变量前缀；同步更新 `.env.example` 和相关 README。
- 新增下游调用时复用 `clients/` 中的超时、错误和流式解析模式，并确保连接、响应和后台任务在成功、异常、取消三条路径上都能释放。
- 打断信号优先于媒体和推理队列。涉及 `interrupt.py`、`orchestrator.py` 或传输队列的改动必须验证：代际隔离、下游 abort、已排期媒体清理以及旧任务不会继续写回。
- 保留类型注解。Python 格式遵循 Ruff 配置：Python 3.11，行宽 100。

### 前端

- 控制通道和媒体通道必须分离；不要把高频二进制媒体帧并入控制 WebSocket。
- 音频是同步主时钟。修改播放器或视频渲染器时保持“视频早到等待、晚到丢帧追赶”的策略。
- 打断后应立即停止音频排期、清空视频队列并重置解码器，不能只更新界面状态。
- 实时媒体热路径避免不必要的 React 重渲染、对象分配和主线程工作。动画优先使用 CSS `transform`/`opacity`，并保留 `prefers-reduced-motion` 支持。
- 保持现有视觉语义：青绿表示输入/识别通路，琥珀表示推理/合成/输出通路。`index.css` 中的 Tailwind v4 `@theme static` 不得随意改回 `@theme`。
- 浏览器目标为支持 WebCodecs 的 Chrome/Edge；麦克风依赖 HTTPS 或 localhost 安全上下文。

## 协议与跨端同步

- WebSocket 控制消息以 `shared/schemas/ws-protocol.md` 为协议基准；前端类型位于 `web/packages/shared/src/types/protocol.ts`，后端处理位于 `services/app/src/dh_app/api/ws.py`。修改消息类型或字段时三处必须同步，并补充两端测试。
- 媒体帧固定为大端序 `[1B type][8B pts_us][4B length][payload]`。修改 framing 时同步检查 Python framing/transport、TypeScript framing/transport 和协议文档。
- 下游服务接口以 `shared/schemas/inference-http-protocol.md` 为基准。HTTP chunk 不等于业务帧边界，解析器必须支持任意拆包与粘包。
- 不要静默改变采样率、PCM 格式、PTS 单位、帧类型值或 abort 路径；这些都是跨进程契约。

## 测试要求

- 后端行为变更至少运行相关测试；涉及共享状态、编排、传输、framing 或打断时运行完整 `uv run pytest`。
- 前端或共享 TypeScript 变更至少运行 `pnpm typecheck`；构建、依赖、CSS 或 Vite 配置变更再运行 `pnpm build`。
- 修复缺陷时优先添加能复现问题的回归测试。异步测试应避免依赖真实时间和外部推理服务，使用现有 fake/mock 模式。
- 不要声称运行了尚不存在的根级端到端或延迟测试。当前验证矩阵见 `tests/index.md`。若改动可能影响首帧、背压或打断延迟，应在交付说明中明确风险与尚缺的实机验证。

## 安全与仓库卫生

- 不提交密钥、内网凭据、真实用户音频、模型权重、生成视频或其他大文件。
- 环境变量示例只能使用空值或无敏感性的占位值。
- 工作区可能已有用户改动。修改前查看 `git status`，只处理任务范围内的文件，不覆盖、回滚或格式化无关改动。
- 不手工编辑锁文件；依赖变更使用对应包管理器更新，并说明原因。

## 完成标准

交付前确认：实现与当前架构一致；跨端协议已同步；取消与资源释放路径完整；相关测试、类型检查或构建已运行；文档和配置示例反映实际行为。最终说明应列出改动、验证结果及任何未完成的实机/GPU/延迟验证。
