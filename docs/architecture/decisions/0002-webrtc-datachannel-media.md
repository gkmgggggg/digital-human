# ADR-0002：使用 WebRTC DataChannel 承载浏览器实时媒体

- 状态：accepted
- 日期：2026-08-27
- 决策者：项目团队
- 关联需求：FR-003、FR-005、FR-305、FR-306、FR-401、NFR-002、NFR-003
- 被替代：系统架构规格中“浏览器媒体使用 WebSocket 直传”的旧决定

## 背景

浏览器与 app 原使用独立媒体 WebSocket 传输上行 PCM、下行 PCM 和已编码 H.264。
该方案缺少 ICE/TURN、传输加密和实时拥塞语义，不适合从单机内网继续扩展。render-svc
已经输出 Annex-B H.264，前端也已用 WebCodecs/Web Audio 完成低延迟解码与同步。

## 候选方案

- WebRTC RTP Track：浏览器原生播放，但 aiortc 需要把当前 PCM/H.264 重新封装或解码重编码，
  会增加 CPU/GPU 成本，并改变现有精确打断和播放进度链路。
- WebRTC DataChannel：保留已验证的媒体格式与播放链，只替换网络传输，能直接复用
  render-svc 的 H.264 和 Transport 抽象。
- 自建 SFU/LiveKit：多人和高并发更成熟，但当前单用户链路引入额外服务和运维面过大。

## 决定

浏览器媒体改用单个 `RTCPeerConnection` 下的 `audio`、`video` 两个 SCTP DataChannel。
控制、字幕、状态和打断继续使用独立 WebSocket；SDP 通过 HTTP 一次性交换。音频使用
可靠有序传输，视频使用 300ms 部分可靠有序传输；继续以应用层 PTS、Web Audio 与
WebCodecs 同步。正常播放排空语义由 ADR-0003 补充。

下行帧增加 `mediaGeneration`，并由 `speak.start` 声明当前代际，确保打断前已经进入
SCTP 缓冲的媒体不会在新一轮被播放。当前方案明确不是 RTP Track；后续若需要浏览器
原生抖动缓冲、RTCP 音画同步或 SFU 多路分发，应新增 ADR。

## 后果

- 获得 DTLS/SCTP 加密、ICE/STUN/TURN 和更适合实时流的拥塞行为。
- render-svc、TTS、编排主链路、WebCodecs 和音频主时钟无需重写。
- app 增加 aiortc/PyAV 系统依赖；生产部署必须开放 ICE UDP 端口并提供 TURN 回退。
- 非 trickle ICE 会增加首次握手时间，ICE restart 和自动会话恢复仍需后续实现。
- DataChannel 不提供 RTP/RTCP 原生音画同步，现有 PTS jitter buffer 仍是必要组件。

## 验证

- 后端单测覆盖双通道路由、上行校验、媒体代际与队列清理。
- 控制协议测试覆盖 WebRTC 能力声明和错误信令。
- 前端执行 TypeScript 类型检查和生产构建。
- 真实 Chrome/Edge 环境验证 host candidate、TURN fallback、连续 10 轮、打断、丢包与同步指标。
