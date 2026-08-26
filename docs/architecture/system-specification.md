# 系统架构规格

> 状态：当前架构基线；未实现内容均显式标注  
> 最后复核：2026-08-25  
> 协议权威来源：`shared/schemas/`

> 定稿决策：**精简 4 服务** ｜ **WebSocket 直传（M1）→ WebRTC（M2+ 可选）** ｜ **React + TS + Vite + shadcn/ui** ｜ **HTTP + SSE 内部通信**
>
> ⚠️ 变更记录：原定原生 WebRTC 自研，评估后**退回 WebSocket 直传**。理由见 §7。

## 一、技术栈总表

| 层 | 选型 | 版本 |
|---|---|---|
| 前端框架 | React + TypeScript + Vite | React 19 / TS 5.x / Vite 6 |
| UI | shadcn/ui（Radix UI + Tailwind CSS v4） | — |
| 状态管理 | Zustand | 5.x |
| 路由 | React Router | 7.x |
| 包管理 | pnpm workspace（monorepo） | 9.x |
| 后端框架 | FastAPI + uvicorn | Python 3.11 |
| 媒体传输 | WebSocket 二进制帧（自定义分帧协议） | — |
| 前端解码 | **WebCodecs** `VideoDecoder` + Web Audio API | Chrome/Edge 94+ |
| 前端采集 | `getUserMedia` + **AudioWorklet** | — |
| 服务端编码 | NVENC（在 render-svc 内） | — |
| 内部通信 | HTTP/1.1 + SSE + chunked | — |
| 校验 | Pydantic v2 | — |
| 可观测 | OpenTelemetry → VictoriaTraces | — |

## 二、服务拆分（4 服务）

```mermaid
flowchart LR
    B["浏览器<br/>React + WebCodecs"] <== "WS 二进制<br/>PCM上行 / H264+PCM下行" ==> A
    B <-- "WS 文本<br/>控制/字幕/状态" --> A

    subgraph A["app · FastAPI ★唯一有状态"]
        A1[WS 连接管理 + 会话状态机]
        A2[流水线编排 + 打断]
        A3[RAG 检索]
        A4[媒体分帧 + 时钟对齐]
    end

    A -- "WebSocket binary<br/>PCM上行" --> ASR[asr-svc]
    ASR -- "WebSocket JSON<br/>partial/final" --> A
    A -- "HTTP<br/>OpenAI 兼容" --> LLM[vLLM]
    LLM -- "SSE token 流" --> A
    A -- "HTTP<br/>分句文本" --> TTS[tts-svc]
    TTS -- "chunked<br/>PCM 块" --> A
    A -- "HTTP chunked<br/>PCM" --> R[render-svc]
    R -- "chunked<br/>H.264 NAL" --> A
    A <--> Q[(Qdrant)]
```

| 服务 | 内容 | 容器 | CUDA | GPU |
|---|---|---|---|---|
| **app** | gateway + orchestrator + rag + 媒体转发 | 自建（CPU 镜像） | — | 仅 embedding/rerank 可能需要 GPU |
| **asr-svc** | 协议网关 + FunASR 2-pass Runtime + FSMN VAD | 自建镜像（官方依赖） | — | CPU |
| **tts-svc** | CosyVoice 2 | 自建 | 12.1 | gpu0 |
| **render-svc** | MuseTalk + NVENC 编码 | 自建 | **12.1** | gpu0 |
| *vLLM* | Qwen3-14B-AWQ | **现成镜像** | 13.0 | gpu1 |

> vLLM 用官方镜像，不算自研服务，故为「4 服务」。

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
                                  ↓ HTTP chunked
                                 app
                                  ↓ WebSocket 二进制帧（加 PTS 头）
                               浏览器
                                  ↓ WebCodecs VideoDecoder
                            VideoFrame → Canvas
```

**收益**：
1. 全链路带宽 ~0.5 MB/s，HTTP chunked 与 WebSocket 都轻松承载
2. NVENC 是 4090 上**独立于 CUDA 核心**的硬件编码器，编码不占推理算力
3. 浏览器端 WebCodecs 直接硬解 H.264，**不经 MSE 缓冲** —— 这是延迟最低的路径

> 这套编码链路在 WebRTC 方案下同样成立，因此**从 WebSocket 升级到 WebRTC 时 render-svc 完全不用改**。

### 3.1 为什么用 WebCodecs 而不是 MSE

| 方案 | 延迟 | 说明 |
|---|---|---|
| **WebCodecs `VideoDecoder`** | **~30-60ms** | ✅ 直接喂 NAL，硬解出 VideoFrame，无容器封装、无缓冲区 |
| MSE + fMP4 | 300ms~1s | ❌ 需 fMP4 封装，且 MSE 内部缓冲不可控，实时场景不可用 |
| JPEG 帧序列 → Canvas | 低 | ❌ 720p@30fps 约 15~30 Mbps，带宽浪费 10 倍 |

**代价**：WebCodecs 需 Chrome/Edge 94+。Safari 16.4+ 支持不完整。
→ **内网场景可要求 Chrome**，这是可接受的约束。需在 `LatencyHUD` 旁做能力检测与降级提示。

### 3.2 ★ 音视频同步：WebSocket 方案必须自己做

WebRTC 免费提供的同步机制，现在要自己实现。**这是本方案最主要的工作量。**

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

**打断时**：立即 `stop()` 所有排期中的 AudioBufferSourceNode，清空视频队列，`VideoDecoder.reset()`。

## 四、后端结构

```
services/app/
├── pyproject.toml                  # uv 管理
├── src/dh_app/
│   ├── main.py                     # FastAPI 入口
│   ├── config.py                   # Pydantic Settings
│   ├── session.py                  # 会话数据与注册表
│   ├── api/
│   │   └── ws.py                   # 控制通道 + 媒体通道
│   ├── media/
│   │   ├── transport.py            # Transport 抽象接口
│   │   ├── ws_transport.py         # WebSocket 实现
│   │   ├── framing.py              # 二进制分帧
│   │   └── backpressure.py         # 有界队列与非关键帧驱逐
│   ├── pipeline/
│   │   ├── fsm.py                  # 会话状态机
│   │   ├── orchestrator.py         # 流水线主循环
│   │   ├── segmenter.py            # LLM 输出分句
│   │   └── interrupt.py            # 打断与代际隔离
│   ├── clients/                    # 全 async 下游客户端
│   │   ├── common.py
│   │   └── asr.py / llm.py / tts.py / render.py
│   └── models/messages.py          # 控制消息模型
└── tests/                          # 后端自动化测试
```

RAG、管理接口、RTC 传输和 telemetry 仍是目标能力，当前仓库中没有对应完整实现。

**三个核心模块**（决定项目成败）：

| 模块 | 职责 | 关键约束 |
|---|---|---|
| `orchestrator.py` | 流水线主循环，串联全链路 | 任何环节不等待上游"完整输出" |
| `segmenter.py` | LLM 流式输出切句 | 首句 ≥6 字即切；句末标点切；≥30 字强制切 |
| `interrupt.py` | 打断 | 独立通道，绕过所有队列；须记录已播出截断点 |

`services/{asr,tts,render}-svc/` 当前以 README、接口契约和部署说明为主，尚未形成完整推理服务骨架。

## 五、前端结构（pnpm monorepo）

```
web/
├── pnpm-workspace.yaml
├── packages/
│   └── shared/src/             # 前端共享
│       ├── types/              # 协议类型和 framing
│       ├── ws/                 # 控制通道
│       └── transport/          # Transport 抽象与 WsTransport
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
└── admin/                          # M2 管理后台占位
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

**③ 静默态与说话态无缝切换**：静默循环视频**本地预加载**，不走动态媒体通道。收到 `speak.start` 才切到下行视频流 —— 省掉待机期的持续带宽与渲染算力。

## 六、接口规格

### 6.1 前后端：WebSocket 双通道

**双通道设计**：控制与媒体分离，互不阻塞。

| 通道 | 端点 | 帧类型 | 内容 |
|---|---|---|---|
| **控制通道** | `/ws/control` | 文本 JSON | 会话、字幕、状态、打断。协议见 `shared/schemas/ws-protocol.md` v0.2 |
| **媒体通道** | `/ws/media/{session_id}` | **二进制** | 上行 PCM，下行 H.264 + PCM |

> 为什么分两条连接：媒体通道持续高频传输，若与控制通道复用，一个大视频帧会阻塞其后的 `interrupt` 信号 —— **打断延迟会被媒体流拖垮**。这与 §6.2 `/v1/abort` 需独立连接是同一个道理。

**媒体帧格式**（大端）：
```
[1B type][8B pts_us][4B length][payload...]

type: 0x01 音频 PCM (s16le)
      0x02 视频 H.264 关键帧 (IDR)
      0x03 视频 H.264 非关键帧
      0x04 视频解码器配置 (SPS/PPS)
      0x10 上行音频 PCM 16k mono
```

首个视频帧前需以 `0x04` 下发 SPS/PPS，具体格式以 `shared/schemas/ws-protocol.md` 为准。

### 6.2 内部：HTTP + SSE

| 调用 | 方法 | 流式方式 |
|---|---|---|
| `app ↔ asr-svc` | `WS /v1/asr/stream` | 二进制 PCM 上行，JSON partial/final 下行，单连接全双工 |
| `app → vLLM` | `POST /v1/chat/completions` | **SSE**（OpenAI 兼容），`stream=true` |
| `app → tts-svc` | `POST /v1/tts/stream` | 响应 **chunked** 二进制 PCM 块 |
| `app → render-svc` | `POST /v1/render/stream` | 请求 chunked PCM，响应 **chunked** H.264 NAL |
| `app → 各服务` | `POST /v1/abort` | **打断专用，独立连接，不排队** |

> `/v1/abort` 必须是独立 HTTP 连接。若复用连接池，打断信号会排在正在传输的响应之后 —— 这个坑很隐蔽，务必注意。

### 6.3 类型对齐

目标链路为：后端 Pydantic 模型 → 生成 OpenAPI → `openapi-typescript` 生成 TS 类型 → `web/packages/shared/src/types/`。

当前仍是手工同步类型；后续应在 CI 中校验类型未漂移，避免前后端字段不一致。

## 七、传输方案决策：为何退回 WebSocket

### 7.1 决策对比

| 维度 | WebSocket 直传（选定） | 原生 WebRTC 自研 |
|---|---|---|
| 内网延迟 | 150~250ms | 100~200ms |
| 需自研的部分 | 分帧协议、jitter buffer、**音视频同步** | 以上全部 **+ ICE/STUN/TURN、SRTP、拥塞控制、ICE restart** |
| 额外工作量 | ~1.5 人周 | ~4 人周 |
| 调试难度 | 低（二进制帧可直接 dump 分析） | 高（ICE 失败难定位） |
| 服务端性能 | 高（纯转发，无编解码） | 中（aiortc 纯 Python，GIL 限制并发） |
| 弱网表现 | 差（无拥塞控制、无 FEC） | 好 |
| 浏览器要求 | Chrome 94+（WebCodecs） | 通用 |

**结论**：内网单机场景延迟差距仅 ~50ms，而工作量差 2.5 人周、稳定性 WebSocket 更好。**先做 WebSocket。**

### 7.2 ⚠️ 但要清楚：省下的不是全部

WebRTC 免费提供、**换成 WebSocket 后仍需自己实现**的：

| 项 | 说明 |
|---|---|
| **音视频同步** | 最主要工作量，见 §3.2。WebRTC 靠 RTP timestamp + RTCP SR 自动完成 |
| **jitter buffer** | 需自己实现并调参 |
| 断线重连与状态恢复 | WS 重连相对简单，但会话状态恢复逻辑要写 |

**真正省掉的**：ICE 候选协商、STUN/TURN 穿透、SRTP 加解密、带宽自适应与拥塞控制、ICE restart。**净省约 2.5 人周。**

### 7.3 已知代价（接受）

- **无拥塞控制**：网络拥塞时 WebSocket 会无限排队导致延迟雪崩。
  → **必须自己做背压**：服务端监测 WS 发送缓冲区，超阈值主动丢非关键帧
- **无 FEC/NACK**：丢包即花屏，需等下一个 IDR 恢复。
  → **缩短 GOP**（建议 1~2 秒一个 IDR），并支持客户端请求关键帧
- **仅限内网**：跨公网部署时无 NAT 穿透能力，届时必须升级 WebRTC

### 7.4 保留升级通道

代码从第一天就按**传输抽象**写，切换成本可控：

```
后端 services/app/src/dh_app/media/
  transport.py       # 抽象接口：send_audio / send_video / on_inbound_audio
  ws_transport.py    # M1 实现
  rtc_transport.py   # M2+ 预留

前端 web/packages/shared/transport/
  Transport.ts       # 同一套接口
  WsTransport.ts     # M1 实现
  RtcTransport.ts    # M2+ 预留
```

**升级到 WebRTC 时无需改动的部分**：render-svc（NVENC 编码链路不变）、pipeline 全部逻辑、控制通道协议、前端 UI 与状态管理。**只换 transport 实现。**

现在做这层抽象成本几乎为零，事后补会很痛。

## 八、服务合并结果

原计划中的 gateway、orchestrator 和 RAG 接入职责已收敛到 `services/app/`。当前目录为：

```
services/
├── app/            ★ gateway + orchestrator + 媒体转发（RAG/RTC 待实现）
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
> 1. `getUserMedia`（麦克风）在非 HTTPS 下**仅 `localhost` 可用**。用 `192.168.5.17` 访问会直接拿不到麦克风 —— 退回 WebSocket **并不能规避这一条**，因为采集仍靠 getUserMedia。
> 2. `AudioWorklet` 同样要求安全上下文。
>
> **解法**：配自签 HTTPS 证书，或开 Chrome 的 `--unsafely-treat-insecure-origin-as-secure=http://192.168.5.17:18080` 开发标志。生产环境必须 HTTPS。

## 十、当前差距

FastAPI 骨架、双 WebSocket、传输抽象、二进制 framing、背压、ASR/TTS 协议网关与部署，
以及浏览器采集/播放/解码/同步骨架已经实现并有对应验证。以下仍未完成：

- 共享类型的 OpenAPI 自动生成与 CI 漂移校验；
- render 推理服务的完整实现和 GPU 容器；
- RAG、管理接口和 telemetry；
- WebRTC 传输实现（仅保留抽象升级边界）；
- ASR 真实麦克风/AEC/噪声和浏览器端到端延迟基线；
- TTS 的目标 GPU 构建、首块延迟、打断释放与端到端验证；
- render 的真实 GPU 与端到端验证。

具体迭代拆分应写入 [`plans/`](../../plans/index.md)，本节只记录架构能力缺口。
