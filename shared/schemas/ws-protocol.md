# 浏览器实时传输协议 v0.6

> 状态：当前实现契约
> 完整说明与时序：[`docs/backend/api-reference.md`](../../docs/backend/api-reference.md)

## 通道与连接顺序

| 通道 | 端点/标签 | 内容 |
|---|---|---|
| 控制 WebSocket | `/ws/control` | 会话、字幕、状态、打断 |
| WebRTC 信令 | `POST /api/webrtc/offer/{session_id}` | 非 trickle ICE 的 SDP offer/answer |
| WebRTC DataChannel | `audio` | 上行 16kHz PCM、下行 24kHz PCM |
| WebRTC DataChannel | `video` | 下行 H.264 配置、关键帧和增量帧 |

控制与媒体保持分离，避免媒体拥塞阻塞 `interrupt`。推荐握手顺序：

1. 连接 `/ws/control`；
2. 接收 `session.ready`，取得 `sessionId` 和 `iceServers`；
3. 创建 `RTCPeerConnection` 以及 `audio`、`video` 两个 DataChannel；
4. 等待本地 ICE gathering 完成，将 SDP offer POST 到信令端点；
5. 设置服务端 SDP answer，等待 PeerConnection 与两个 DataChannel 均为 `open`；
6. 发送 `session.start`。

当前信令为一次性、非 trickle ICE。ICE restart 与会话自动恢复尚未实现。未知
`session_id` 返回 HTTP 404，非法 SDP 返回 HTTP 400。

## 客户端 → 服务端控制消息

| type | 字段 | 约束/默认值 | 说明 |
|---|---|---|---|
| `session.start` | `avatarId`, `voiceId`, `kbId` | 均可省略 | 开启会话；省略时使用后台默认资源，无可用绑定时回退兼容 ID |
| `text.input` | `text` | string，1～500 字符 | 无麦文本输入 |
| `interrupt` | — | — | 手动打断 |
| `playback.progress` | `utteranceId`, `spokenChars` | 字符数 ≥0 | 回报实际播放进度 |
| `playback.finished` | `utteranceId` | 当前发言 | 已播放到服务端声明的最终音频 PTS |
| `session.end` | — | — | 结束会话 |

## 服务端 → 客户端控制消息

| type | 字段 | 说明 |
|---|---|---|
| `session.ready` | `sessionId`, `audioSampleRate`, `micSampleRate`, `transport`, `iceServers` | `transport` 固定为 `webrtc` |
| `asr.partial` / `asr.final` | `text` | 识别中间/最终文本 |
| `llm.delta` | `text` | 回复增量文本 |
| `assistant.text` | `text`, `source` | 预置助手文本；当前 `source` 固定为 `welcome` |
| `state` | `value` | `idle` / `listening` / `thinking` / `speaking` |
| `media.start` | `mediaGeneration` | 开放一个媒体代际；会话开始及每次打断恢复后发送 |
| `speak.start` | `utteranceId`, `mediaGeneration` | 开始播报并声明允许播放的媒体代际 |
| `speak.stop` | `utteranceId`, `reason`, `finalPtsUs` | `finished` 携带最终音频 PTS；`interrupted` 不携带 |
| `error` | `code`, `msg` | 结构化错误 |

`session.ready` 示例：

```json
{
  "type": "session.ready",
  "sessionId": "s_7b6fbfe2a248",
  "audioSampleRate": 24000,
  "micSampleRate": 16000,
  "transport": "webrtc",
  "iceServers": [{"urls": "turn:turn.example.internal:3478", "username": "short-lived"}]
}
```

TURN 凭据应为短期凭据；不得在仓库或日志中保存生产密码。

## WebRTC 媒体消息

DataChannel 每条二进制消息承载一个完整应用帧。基础媒体帧仍为大端序：

```text
[1B type][8B pts_us][4B length][payload]
```

上行 `audio` 消息直接使用基础帧，类型只能是 `0x10`。下行消息在基础帧前增加
4 字节无符号媒体代际：

```text
[4B media_generation][1B type][8B pts_us][4B length][payload]
```

| type | 方向/通道 | 内容 |
|---|---|---|
| `0x01` | S→C `audio` | PCM s16le 24kHz mono |
| `0x02` | S→C `video` | H.264 关键帧（IDR） |
| `0x03` | S→C `video` | H.264 非关键帧 |
| `0x04` | S→C `video` | H.264 解码器配置（SPS/PPS） |
| `0x10` | C→S `audio` | PCM s16le 16kHz mono，推荐 20ms/包 |

客户端只播放最新 `media.start.mediaGeneration` 或 `speak.start.mediaGeneration` 对应的下行帧，
旧代际必须丢弃。会话开始后视频持续存在：listening、thinking 与非说话时段使用同一套静默
微动作，说话时在同一 H.264 解码时间线上切换为口型帧。未排期语音时，视频同步时钟退回
AudioContext 的墙钟，不能因状态切换重置视频时间线。

收到 `speak.stop(reason=interrupted)` 后立即停止音频、清空视频队列并重置解码器；随后等待
新的 `media.start`，其第一帧应为 IDR。收到 `speak.stop(reason=finished)` 后继续保留当前视频流，
直到音频播放到 `finalPtsUs` 后发送 `playback.finished`；只重置音频锚点，不清空视频或解码器。
服务端收到确认后才从 speaking 切回 listening。

`audio` DataChannel 使用可靠有序传输，保证最终 PTS 前的 PCM 不因过期而缺失；`video`
DataChannel 使用 300ms 部分可靠有序传输，允许过期画面让位于实时性。音频和视频分通道，
避免大视频帧阻塞音频；控制 WebSocket 独立，因此打断不受 SCTP 媒体队列影响。当前媒体
仍由应用层 Web Audio/WebCodecs 按统一微秒 PTS 同步，并非 WebRTC RTP Track。

## 错误码

`BAD_MESSAGE`、`ASR_TIMEOUT`、`LLM_TIMEOUT`、`RENDER_BUSY` 已使用；
`SESSION_EXPIRED`、`CONTENT_BLOCKED` 预留。非法控制消息返回 `BAD_MESSAGE`，控制连接保持存活。
