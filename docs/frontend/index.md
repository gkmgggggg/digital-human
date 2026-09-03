# 前端架构

> 实现位置：`web/client/`、`web/admin/`、`web/packages/shared/`
> 技术栈：React 19、TypeScript、Vite、Tailwind CSS v4、Zustand、TanStack Query、WebCodecs、Web Audio API

## 职责边界

浏览器端负责采集麦克风音频、维护控制与媒体双通道、展示服务端会话状态、播放 PCM 音频并解码 H.264 视频。业务会话状态由服务端持有，前端不自行推断权威状态。

## 不可破坏的约束

- 控制 JSON 使用独立 WebSocket；高频媒体使用 WebRTC audio/video DataChannel，打断不能排在媒体队列之后。
- 有语音时音频是播放主时钟；静默时视频使用 AudioContext 墙钟继续推进。视频早到则等待，晚到则丢弃非关键帧追赶。
- 打断时立即停止音频排期、清空视频队列并重置解码器。
- 解码器 configure/reset 后必须丢弃非关键帧，直到新媒体代际的首个 IDR 到达；打断时先拒绝旧媒体代际，避免跨通道迟到帧进入新解码器。
- 正常说完只重置音频锚点，保留持续视频队列、解码器和会话 PTS。
- 媒体热路径避免 React 重渲染和多余对象分配；动效优先使用 `transform` 和 `opacity`。
- 青绿表示输入/识别，琥珀表示推理/合成/输出；保留 `prefers-reduced-motion`。
- 输出音量由 `AudioPlayer` 的 `GainNode` 在播放图内调节；静音与音量改变不得暂停、重排或重建音频源，以免改变 PTS 和视频同步主时钟。
- 麦克风依赖 HTTPS 或 localhost，目标浏览器为支持 WebCodecs 的 Chrome/Edge。
- AudioWorklet 必须经 Vite 的 `?url` 解析地址，且该文件不得被内联：写死 `/mic-worklet.js`
  在 admin 的 `base: '/admin/'` 下会 404，内联成 `data:` URI 则在严格 CSP 下被
  `addModule()` 拒绝。两个 app 的 `vite.config.ts` 都显式关闭了它的内联。
- 管理后台里播放媒体时，`AudioContext` 必须在用户手势内创建，并在组件卸载时
  连同解码器一起释放，否则切页后仍会占着后端渲染会话与 GPU。

## 主要模块

| 模块 | 职责 |
|---|---|
| `client/hooks/useConversation.ts` | 会话连接、事件编排与资源释放 |
| `shared/media/AudioCapture.ts` | AudioWorklet 采集与 16kHz PCM 上行 |
| `shared/media/AudioPlayer.ts` | 24kHz PCM 排期、播放进度和不影响排期的输出增益控制 |
| `shared/media/VideoRenderer.ts` | H.264 WebCodecs 解码与 Canvas 呈现 |
| `shared/media/SyncClock.ts` | 说话时以音频 PTS、静默时以墙钟驱动视频同步 |
| `packages/shared` | 协议类型、framing、`RtcTransport` 和媒体代际过滤 |

媒体四件套位于 `web/packages/shared/src/media/`，以 `@dh/shared/media` 子路径导出，
由对话客户端与管理后台的服务自测页共用。它刻意不进 `@dh/shared` 根导出：
`VideoRenderer` 依赖 WebCodecs 全局类型，走根导出会让所有消费者的类型图被迫拉进这些声明。

WebRTC 当前使用 SCTP DataChannel 而非 RTP Track，因此应用层音频主时钟、WebCodecs 和
打断清理仍是必要组件。更完整的结构与传输决策见[系统架构规格](../architecture/system-specification.md)
及 [ADR-0002](../architecture/decisions/0002-webrtc-datachannel-media.md)。本地运行方式见
[`web/client/README.md`](../../web/client/README.md)。

## 管理后台

`web/admin/` 是独立 React 应用，生产由 app 同源托管在 `/admin`，不进入对话端媒体热路径。
后台使用 TanStack Query 管理服务端状态并按路由懒加载；视觉采用浅色纸面控制室，同时保留
青绿表示输入/健康、琥珀表示输出/处理中的语义。运行方式见
[`web/admin/README.md`](../../web/admin/README.md)。

后台的「服务自测」页（`/admin/debug`）会对四个推理服务各跑一次真实推理，
是唯一进入媒体路径的管理页：TTS 与渲染自测复用 `@dh/shared/media` 的播放器、
视频渲染器与同步时钟，ASR 自测复用同一个麦克风采集器。接口与事件见
[后端接口参考 §3.3](../backend/api-reference.md)，取舍见
[ADR-0008](../architecture/decisions/0008-admin-debug-sse.md)。

开发时对话客户端使用 `5273`，Admin 使用独立的 `5274`：

| 应用 | 开发命令 | 访问地址 |
|---|---|---|
| 对话客户端 | `pnpm dev` | `http://localhost:5273/` |
| Admin | `pnpm dev:admin` | `http://localhost:5274/admin/` |

生产不使用这两个 Vite 开发端口；Admin 构建产物由 FastAPI 在 `/admin/`
托管。页面打开后如出现 `ADMIN_NOT_CONFIGURED`，表示后端管理员环境变量未配置，
与 Admin Vite 服务器是否可达无关。

## 变更检查

前端或共享 TypeScript 变更至少运行 `pnpm typecheck`；依赖、CSS、Vite 或构建链变更再运行 `pnpm build`。协议字段或媒体 framing 变更还必须同步 [`shared/schemas/`](../../shared/schemas/)、后端处理和两端测试。
