# 系统架构规格

> 状态：当前架构基线；未实现内容均显式标注  
> 最后复核：2026-08-28
> 协议权威来源：`shared/schemas/`

> 定稿决策：**4 类自研服务，render 可多实例** ｜ **WebRTC DataChannel 媒体 + 独立控制 WebSocket** ｜ **React + TS + Vite** ｜ **HTTP/SSE + 全双工 WebSocket 内部通信** ｜ **app 内置 Admin 控制面**
>
> 传输决策与边界见 [ADR-0002](decisions/0002-webrtc-datachannel-media.md)。

## 一、技术栈总表

| 层 | 选型 | 版本 |
|---|---|---|
| 前端框架 | React + TypeScript + Vite | React 19 / TS 5.x / Vite 6 |
| UI | Tailwind CSS v4 + 项目内语义组件 | 4.x |
| 状态管理 | Zustand（对话端）+ TanStack Query（Admin） | 5.x |
| 路由 | React Router | 7.x |
| 包管理 | pnpm workspace（monorepo） | 10.x |
| 后端框架 | FastAPI + uvicorn | Python 3.11 |
| 控制面持久化 | SQLAlchemy async + SQLite + Alembic | SQLAlchemy 2.x |
| Admin 鉴权 | Argon2 + 服务端 Cookie 会话 + CSRF | — |
| 媒体传输 | aiortc WebRTC + audio/video SCTP DataChannel | aiortc 1.x |
| 前端解码 | **WebCodecs** `VideoDecoder` + Web Audio API | Chrome/Edge 94+ |
| 前端采集 | `getUserMedia` + **AudioWorklet** | — |
| 服务端编码 | NVENC（在 render-svc 内） | — |
| 内部通信 | HTTP/1.1 + SSE；ASR/render 使用 WebSocket | — |
| 校验 | Pydantic v2 | — |
| 可观测 | OpenTelemetry → VictoriaTraces | — |

## 二、服务拆分（4 类自研服务）

```mermaid
flowchart LR
    B["浏览器<br/>React + WebCodecs"] <== "WebRTC DataChannel<br/>PCM上行 / H264+PCM下行" ==> A
    B <-- "WS 文本<br/>控制/字幕/状态" --> A
    O["Admin 浏览器<br/>React + TanStack Query"] -- "HTTPS<br/>/admin + /api/admin" --> A

    subgraph A["app · FastAPI ★唯一有状态"]
        A1[控制 WS + WebRTC + 会话状态机]
        A2[流水线编排 + 打断]
        A3[RAG 接入（待实现）]
        A4[媒体分帧 + 时钟对齐]
        A5[Admin API + 有界异步记录]
    end

    A -- "WebSocket binary<br/>PCM上行" --> ASR[asr-svc]
    ASR -- "WebSocket JSON<br/>partial/final" --> A
    A -- "HTTP<br/>OpenAI 兼容" --> LLM[vLLM]
    LLM -- "SSE token 流" --> A
    A -- "HTTP<br/>分句文本" --> TTS[tts-svc]
    TTS -- "chunked<br/>PCM 块" --> A
    A -- "按形象路由<br/>PCM WebSocket" --> R1[MuseTalk render :19004]
    A -- "按形象路由<br/>PCM WebSocket" --> R2[FlashHead render :19005]
    R1 -- "H.264 NAL" --> A
    R2 -- "H.264 NAL" --> A
    A <--> Q[(Qdrant)]
    A5 --> DB[(SQLite)]
    A5 --> FS[(本地资产目录)]
```

| 服务 | 内容 | 容器 | CUDA | GPU |
|---|---|---|---|---|
| **app** | gateway + orchestrator + 媒体转发 + Admin；RAG 待接入 | 自建（CPU 镜像） | — | 仅未来 embedding/rerank 可能需要 GPU |
| **asr-svc** | 协议网关 + FunASR 2-pass Runtime + FSMN VAD | 自建镜像（官方依赖） | — | CPU |
| **tts-svc** | CosyVoice 2 | 自建 | 12.1 | gpu0 |
| **MuseTalk render** | MuseTalk + NVENC 编码 | 独立 Python 环境 | **12.1** | gpu0，容量待实测 |
| **FlashHead render** | SoulX-FlashHead Lite + Wav2Vec + NVENC | 独立 Python 环境 | **12.8** | gpu0，容量待实测 |
| *vLLM* | Qwen3-14B-AWQ | **现成镜像** | 13.0 | gpu1 |

> vLLM 用官方镜像，不算自研服务。MuseTalk 与 FlashHead 是同一 render 协议服务类型的两个
> 独立实例，因此仍为 4 类自研服务，但启用双后端时进程数增加 1。

## 三、⚠️ 关键设计：全链路只传压缩后的 H.264

720p@30fps 的**原始帧**约 **660 MB/s**，无论跨进程还是跨网络都不可能直传。

**解法：render-svc 内部完成 NVENC 硬编码，此后全链路传输的都是 H.264 NAL（约 2~4 Mbps）。**

```
render-svc 进程内：
  PCM 音频 → MuseTalk 推理 → BGR 帧（显存内）
                                  ↓ 不回传主机内存
                            NVENC 硬编码（4090 独立编码器）
                                  ↓
                          H.264 NAL ~2-4 Mbps
                                  ↓ WebSocket binary
                                 app
                                  ↓ WebRTC video DataChannel（加代际与 PTS 头）
                               浏览器
                                  ↓ WebCodecs VideoDecoder
                            VideoFrame → Canvas
```

**收益**：
1. 全链路带宽 ~0.5 MB/s，内部 WebSocket 与浏览器 WebRTC DataChannel 都可承载
2. NVENC 是 4090 上**独立于 CUDA 核心**的硬件编码器，编码不占推理算力
3. 浏览器端 WebCodecs 直接硬解 H.264，**不经 MSE 缓冲** —— 这是延迟最低的路径

> WebRTC 传输直接复用 render-svc 的已编码 H.264，render-svc 无需解码或重编码。

### 3.1 为什么用 WebCodecs 而不是 MSE

| 方案 | 延迟 | 说明 |
|---|---|---|
| **WebCodecs `VideoDecoder`** | **~30-60ms** | ✅ 直接喂 NAL，硬解出 VideoFrame，无容器封装、无缓冲区 |
| MSE + fMP4 | 300ms~1s | ❌ 需 fMP4 封装，且 MSE 内部缓冲不可控，实时场景不可用 |
| JPEG 帧序列 → Canvas | 低 | ❌ 720p@30fps 约 15~30 Mbps，带宽浪费 10 倍 |

**代价**：WebCodecs 需 Chrome/Edge 94+。Safari 16.4+ 支持不完整。
→ **内网场景可要求 Chrome**，这是可接受的约束。需在 `LatencyHUD` 旁做能力检测与降级提示。

### 3.2 ★ 音视频同步：DataChannel 仍使用应用层 PTS

当前使用 SCTP DataChannel 而非 RTP Track，因此没有 RTP timestamp/RTCP SR 的原生音画同步；
继续使用统一音频采样时钟 PTS。

**协议设计**：每个媒体帧带统一时间基（音频采样时钟）的 PTS。

```
[1B type][8B pts_us][4B len][payload]
  type: 0x01=音频PCM  0x02=视频H264关键帧  0x03=视频H264非关键帧
```

**播放策略**：
- **音频为主时钟**。PCM 块送入 Web Audio 的 `AudioBufferSourceNode` 队列，按 `AudioContext.currentTime` 精确排期
- **视频追音频**。解码出的 `VideoFrame` 进入待渲染队列，比对其 PTS 与当前音频播放位置：
  - 早于音频 > 40ms → 等待
  - 晚于音频 > 80ms → **丢帧追赶**（宁可丢帧，不可失同步）
- **jitter buffer**：固定 80~120ms，可配。太小卡顿，太大延迟。这个值需实测调优

**打断时**：立即 `stop()` 所有排期中的 AudioBufferSourceNode，清空视频队列，
`VideoDecoder.reset()`，并按 `mediaGeneration` 丢弃已进入 SCTP 缓冲的旧媒体。

## 四、后端结构

```
services/app/
├── alembic.ini                    # Alembic 配置
├── migrations/                   # Admin 数据库迁移
├── pyproject.toml                  # uv 管理
├── src/dh_app/
│   ├── main.py                     # FastAPI 入口
│   ├── config.py                   # Pydantic Settings
│   ├── session.py                  # 会话数据与注册表
│   ├── admin/                      # 模型、鉴权、默认解析、异步记录
│   ├── api/
│   │   ├── ws.py                   # 控制 WebSocket + WebRTC SDP 信令
│   │   └── admin.py                # Admin HTTP API 与资产输出
│   ├── media/
│   │   ├── transport.py            # Transport 抽象接口
│   │   ├── rtc_transport.py        # WebRTC 双 DataChannel 实现
│   │   ├── framing.py              # 二进制分帧
│   │   └── backpressure.py         # 有界队列与非关键帧驱逐
│   ├── pipeline/
│   │   ├── fsm.py                  # 会话状态机
│   │   ├── orchestrator.py         # 会话入口与组件生命周期协调
│   │   ├── runtime.py              # 会话任务与流运行时状态
│   │   ├── input_pipeline.py       # ASR 输入事件流
│   │   ├── reply_pipeline.py       # LLM→分句→TTS 发言流
│   │   ├── render_relay.py         # 持续 Render 流与媒体转发
│   │   ├── state.py                # 状态变更与消息推送
│   │   ├── segmenter.py            # LLM 输出分句
│   │   └── interrupt.py            # 打断与代际隔离
│   ├── clients/                    # 全 async 下游客户端
│   │   ├── common.py
│   │   └── asr.py / llm.py / tts.py / render.py
│   └── models/messages.py          # 控制消息模型
└── tests/                          # 后端自动化测试
```

Admin 管理接口与同源 SPA 已实现；RAG 处理器与完整 OpenTelemetry 仍是目标能力。
WebRTC 已实现，待真实网络与 TURN 验收。

**三个核心模块**（决定项目成败）：

| 模块 | 职责 | 关键约束 |
|---|---|---|
| `orchestrator.py` 与流水线组件 | 协调会话入口并串联全链路 | 任何环节不等待上游"完整输出" |
| `segmenter.py` | LLM 流式输出切句 | 首句 ≥6 字即切；句末标点切；≥30 字强制切 |
| `interrupt.py` | 打断 | 独立通道，绕过所有队列；须记录已播出截断点 |

### 4.1 Admin 控制面与实时链路的隔离

Admin 与实时 API 共享 app 的进程和生命周期，但不共享媒体队列。会话事件通过
有界 `asyncio.Queue` 以 `put_nowait` 投递给后台记录器；队列满或数据库故障时记录可缺失，
但不能阻塞 ASR、LLM、TTS、render 或打断。

新会话在 `session.start` 时一次性解析资源默认值和已发布人设，快照后不跟随管理修改。
资产文件只通过鉴权 API 预览或下载，不作为公开静态目录。详细数据流和故障边界见
[Admin 控制面架构](admin-control-plane.md)，单节点选型见
[ADR-0005](decisions/0005-admin-control-plane-in-app.md)。

`services/{asr,tts,render}-svc/` 均已实现本仓库协议对应的服务入口、流式处理、取消路径和
自动化测试。ASR、TTS 已提供容器部署配置；render-svc 当前复用服务器上既有的 MuseTalk
或 SoulX-FlashHead Python 运行时，并通过 `DH_RENDER_BACKEND` 启动成两个独立实例，尚未形成
自包含的 GPU 容器。各服务的真实模型性能与
端到端指标仍须按目标环境验收，不能用协议层自动化测试代替。

## 五、前端结构（pnpm monorepo）

```
web/
├── pnpm-workspace.yaml
├── packages/
│   └── shared/src/             # 前端共享
│       ├── types/              # 协议类型和 framing
│       ├── ws/                 # 控制通道
│       └── transport/          # Transport 抽象与 RtcTransport
├── client/                     # 对话端
│   └── src/
│       ├── components/
│       │   ├── AvatarStage.tsx
│       │   ├── SignalChain.tsx
│       │   ├── Telemetry.tsx
│       │   ├── TranscriptBar.tsx
│       │   └── VoiceControl.tsx
│       ├── hooks/
│       │   └── useConversation.ts
│       ├── media/                  # 采集、播放、解码、同步
│       └── store/session.ts        # Zustand
└── admin/                          # React 管理后台，独立 Vite 开发应用
    └── src/
        ├── pages/                  # 总览、资源、人设、会话、系统
        ├── components/             # 布局与可访问基础组件
        └── api.ts                  # Cookie/CSRF 管理与统一错误
```

### 前端三个必须做对的点

**① 麦克风必须开启浏览器音频处理** —— 否则打断会被数字人自己的声音误触发：
```ts
getUserMedia({ audio: {
  echoCancellation: true,   // 必须：消除扬声器回声
  noiseSuppression: true,
  autoGainControl: true,
  channelCount: 1,
  sampleRate: 16000,
}})
```

**② 用 `<canvas>` 而非 `<video>`** —— WebCodecs 解出的是 `VideoFrame` 对象，需自行绘制。配合 `requestAnimationFrame` 按同步时钟渲染。

**②b 上行采集用 AudioWorklet，不要用 MediaRecorder** —— MediaRecorder 输出 webm/opus，带编码延迟且服务端要解码。AudioWorklet 直接拿 Float32 PCM，降采样到 16k 后发送，每包 20~40ms。

**③ 静默态与说话态共用持续视频**：render-svc 从会话开始固定帧率输出。静默、listening
和 thinking 直接输出预处理基础帧，不执行口型推理；speaking 在同一编码与 PTS 时间线上切换
为 MuseTalk 帧。浏览器不切换素材源，正常说完也不重置解码器。

## 六、接口规格

### 6.1 前后端：控制 WebSocket + WebRTC 媒体

**分离设计**：控制与媒体分离，音频与视频也使用独立 DataChannel。

| 通道 | 端点/标签 | 帧类型 | 内容 |
|---|---|---|---|
| **控制通道** | `/ws/control` | 文本 JSON | 会话、字幕、状态、打断。协议见 `shared/schemas/ws-protocol.md` v0.6 |
| **信令** | `POST /api/webrtc/offer/{session_id}` | JSON SDP | 非 trickle offer/answer |
| **音频媒体** | WebRTC `audio` | 二进制 | 上行 16k PCM、下行 24k PCM |
| **视频媒体** | WebRTC `video` | 二进制 | 下行 H.264 配置、IDR 与增量帧 |

> 控制 WebSocket 不承载媒体，`interrupt` 不会排在 SCTP 媒体队列之后。音频与视频分
> DataChannel，避免大 H.264 帧阻塞 PCM。

**下行媒体帧格式**（大端；上行不含 `media_generation`）：
```
[4B media_generation][1B type][8B pts_us][4B length][payload...]

type: 0x01 音频 PCM (s16le)
      0x02 视频 H.264 关键帧 (IDR)
      0x03 视频 H.264 非关键帧
      0x04 视频解码器配置 (SPS/PPS)
      0x10 上行音频 PCM 16k mono
```

首个视频帧前需以 `0x04` 下发 SPS/PPS，具体格式以 `shared/schemas/ws-protocol.md` 为准。

### 6.2 内部：HTTP/SSE + 全双工 WebSocket

| 调用 | 方法 | 流式方式 |
|---|---|---|
| `app ↔ asr-svc` | `WS /v1/asr/stream` | 二进制 PCM 上行，JSON partial/final 下行，单连接全双工 |
| `app → vLLM` | `POST /v1/chat/completions` | **SSE**（OpenAI 兼容），`stream=true` |
| `app → tts-svc` | `POST /v1/tts/stream` | 响应 **chunked** 二进制 PCM 块 |
| `app ↔ render-svc` | `WS /v1/render/stream` | 会话级连接；PCM 上行，持续 PCM/H.264 与控制事件下行 |
| `app → 各服务` | `POST /v1/abort` | **打断专用，独立连接，不排队** |

> `/v1/abort` 必须是独立 HTTP 连接。若复用连接池，打断信号会排在正在传输的响应之后 —— 这个坑很隐蔽，务必注意。

### 6.3 类型对齐

目标链路为：后端 Pydantic 模型 → 生成 OpenAPI → `openapi-typescript` 生成 TS 类型 → `web/packages/shared/src/types/`。

当前仍是手工同步类型；后续应在 CI 中校验类型未漂移，避免前后端字段不一致。

## 七、传输方案决策：WebRTC DataChannel

决策细节以 [ADR-0002](decisions/0002-webrtc-datachannel-media.md) 为准。当前选用
`RTCPeerConnection + audio/video DataChannel`，而不是 RTP Track 或外部 SFU。

| 维度 | 当前实现 |
|---|---|
| 上行 | `audio` DataChannel，16kHz mono s16le PCM |
| 下行 | `audio` 传 24kHz PCM，`video` 传 Annex-B H.264 |
| 信令 | HTTP 非 trickle SDP offer/answer |
| 穿透 | ICE server 配置支持 STUN/TURN；同网段可使用 host candidate |
| 加密 | WebRTC DTLS/SCTP |
| 同步 | 应用层统一 PTS + Web Audio/WebCodecs，不使用 RTP/RTCP 同步 |
| 打断 | 独立控制 WebSocket + 下行媒体代际过滤 |

选择 DataChannel 的核心原因是 render-svc 已输出可直接解码的 H.264；RTP Track 会迫使
app 重新封装或解码重编码。该选择保留低延迟播放链和精确打断，但也意味着应用层 jitter
buffer、PTS 同步和播放进度仍需维护。

已知限制：非 trickle ICE 首次连接较慢；ICE restart、断线自动恢复和 SFU 多路分发尚未
实现。生产部署必须验证 UDP 防火墙规则与 TURN fallback，不能只在 localhost 验收。

## 八、服务合并结果

原计划中的 gateway、orchestrator 和 RAG 接入职责已收敛到 `services/app/`。当前目录为：

```
services/
├── app/            ★ gateway + orchestrator + WebRTC 媒体转发 + Admin（RAG 待实现）
├── asr-svc/
├── llm-svc/
├── tts-svc/
└── render-svc/
```
`llm-svc/` 改为仅存放 vLLM 的 compose 片段与启动参数，不含自研代码。

## 九、开发环境

| 环境 | 位置 | 说明 |
|---|---|---|
| 前端 | **Mac 本地** | `pnpm dev`，通过 Vite proxy 连服务器 app |
| Admin | **Mac 本地** | `pnpm dev:admin`，独立端口 5274 并代理 `/api` |
| app | Mac 或服务器 | 纯 CPU，本地开发更快 |
| asr/tts/render | **仅服务器** | ASR 当前为 CPU Runtime；TTS/render 需 GPU |

Mac 直连服务器服务，无需本地 GPU：
```ts
// vite.config.ts
proxy: {
  '/api': { target: 'http://192.168.5.17:18080', changeOrigin: true },
  '/ws':  { target: 'ws://192.168.5.17:18080', ws: true },
}
```

> ⚠️ **两个浏览器安全限制，第一天就会遇到**：
> 1. `getUserMedia`（麦克风）在非 HTTPS 下**仅 `localhost` 可用**。用 `192.168.5.17` 访问会直接拿不到麦克风。
> 2. `AudioWorklet` 同样要求安全上下文。
>
> **解法**：配自签 HTTPS 证书，或开 Chrome 的 `--unsafely-treat-insecure-origin-as-secure=http://192.168.5.17:18080` 开发标志。生产环境必须 HTTPS。

## 十、当前差距

FastAPI 骨架、控制 WebSocket、WebRTC DataChannel、传输抽象、二进制 framing、背压，
ASR/TTS/render 协议服务，以及浏览器采集、播放、解码和同步骨架已经实现，并有对应的
协议层或模块级自动化验证。以下仍未完成：

- 共享类型的 OpenAPI 自动生成与 CI 漂移校验；
- render-svc 的自包含 GPU 容器，以及目标环境下的并发和长会话稳定性基线；
- 音色注册和 RAG 索引处理器；形象预处理已接入，仍待真实素材与 GPU 峰值验收；
- 完整 OpenTelemetry 指标与生产告警链路；
- WebRTC TURN fallback、ICE restart 与弱网/跨 NAT 实机验收；
- ASR 真实麦克风/AEC/噪声和浏览器端到端延迟基线；
- TTS 的目标 GPU 构建、首块延迟、打断释放与端到端验证；
- render 与既有 MuseTalk GPU 运行时的正式端到端性能验收。

具体迭代拆分应写入 [`plans/`](../../plans/index.md)，本节只记录架构能力缺口。
