# Digital Human · 实时对话数字人系统

全私有化部署的实时数字人对话系统。核心链路为：

`浏览器音频 → ASR → LLM → 流式分句 → TTS → 口型渲染 → 浏览器播放`

系统以低延迟、可打断、音画同步和私有化为优先目标，所有处理环节保持流式，不等待上游完整输出。

## 文档驱动开发

项目的统一文档入口是 [`docs/index.md`](docs/index.md)。开发前先确认需求、架构边界和验证方式：

- [产品需求与验收基线](docs/product/requirements.md)
- [系统架构](docs/architecture/index.md)
- [前端架构](docs/frontend/index.md) / [后端架构](docs/backend/index.md)
- [开发与运维指南](docs/guides/index.md)
- [迭代计划](plans/index.md)
- [测试策略与验证边界](tests/index.md)
- [发布记录](docs/release-notes/index.md)

跨端消息和媒体协议以 [`shared/schemas/`](shared/schemas/) 为权威契约。功能变更遵循[文档驱动开发流程](docs/guides/document-driven-development.md)：先明确需求、设计和验证，再同步实现、测试与发布说明。

## 当前实现

| 路径 | 当前职责 |
|---|---|
| `services/app/` | FastAPI + asyncio + aiortc 后端；控制网关、会话状态、流水线编排、WebRTC 媒体转发和 Admin 控制面 |
| `services/asr-svc/` | FunASR Runtime 协议网关；PCM 流入，识别结果与 VAD 流出 |
| `services/tts-svc/` | CosyVoice 2 协议网关；分句文本入，24kHz PCM 流出，支持音色在线注册 |
| `services/render-svc/` | 口型渲染与 NVENC 编码；MuseTalk 与 FlashHead 双后端，按形象分流 |
| `services/llm-svc/` | 仅部署说明；推理由外部 OpenAI 兼容端点（vLLM）提供 |
| `web/client/` | React 19 + TypeScript + Vite 对话客户端 |
| `web/admin/` | React 19 + TypeScript + Vite 管理后台 |
| `web/packages/shared/` | 前端共享协议类型、framing 与传输抽象 |
| `shared/schemas/` | 控制 WebSocket、WebRTC 媒体帧和内部推理流协议 |
| `assets/` | 人设与素材占位；模型权重、形象视频和音色不进入 Git |

各服务均已实现协议网关与自动化测试，但 TTS、render 的真实 GPU 表现，以及首帧、打断和音画
同步的实机延迟指标尚未验收。各需求项的准确实现状态以[产品需求与验收基线](docs/product/requirements.md)
为准，不要以本表推断某项功能已通过实机验证。

## 本地开发

后端：

```bash
cd services/app
uv sync --extra dev
uv run pytest
uv run ruff check .
uv run uvicorn dh_app.main:app --reload --port 18080
```

前端：

```bash
cd web
pnpm install
pnpm typecheck
pnpm build
pnpm dev
```

`pnpm dev` 启动对话客户端，访问 <http://localhost:5273/>。管理后台需要另行启动：

```bash
cd web
pnpm dev:admin
```

Admin 开发地址为 <http://localhost:5274/admin/>，不是 `5273/admin`。生产构建后由
FastAPI 在后端同源 `/admin/` 托管。登录前还需在 app 中配置管理员环境变量，
详见 [`web/admin/README.md`](web/admin/README.md)。

浏览器麦克风需要 HTTPS 或 localhost 安全上下文，目标浏览器为支持 WebCodecs 的 Chrome/Edge。服务器部署与环境限制见[部署指南](docs/guides/index.md)。

## 关键约束

- 控制 WebSocket 与 WebRTC 媒体通道分离，打断信号优先于媒体与推理队列。
- 音频是同步主时钟；视频早到等待、晚到丢非关键帧追赶。
- 会话状态集中在 `services/app`；推理下游保持无状态、可取消、可重启。
- 任何协议变更都同步 schema、前端类型、后端处理和两端测试。
- 不提交密钥、真实用户音频、模型权重、生成视频或其他大文件。
