# WebSocket 消息协议 v0.2

> 状态：当前实现契约<br>
> 完整说明与时序：[`docs/backend/api-reference.md`](../../docs/backend/api-reference.md)

## 双通道与连接顺序

| 通道 | 端点 | 帧类型 | 内容 |
|---|---|---|---|
| 控制通道 | `/ws/control` | UTF-8 JSON 文本 | 会话、字幕、状态、打断 |
| 媒体通道 | `/ws/media/{session_id}` | 二进制 | 上行 PCM / 下行 H.264 + PCM |

媒体和控制分离，避免大媒体帧阻塞 `interrupt`。推荐握手顺序：

1. 连接 `/ws/control`；
2. 接收 `session.ready` 并取得 `sessionId`；
3. 连接 `/ws/media/{sessionId}`；
4. 发送 `session.start`。

媒体通道收到未知 `session_id` 时以 close code `4404`、reason `session not found` 拒绝连接。

## 客户端 → 服务端

| type | 字段 | 约束/默认值 | 说明 |
|---|---|---|---|
| `session.start` | `avatarId`, `voiceId`, `kbId` | 均可省略；默认 `avatar_default`、`voice_default`、`kb_default` | 开启会话 |
| `text.input` | `text` | string，1～500 字符 | 无麦文本输入 |
| `interrupt` | — | — | 手动打断 |
| `playback.progress` | `utteranceId`, `spokenChars` | ID 为 string；字符数为 integer 且 ≥0 | 回报实际播放进度 |
| `session.end` | — | — | 结束会话 |

示例：

```json
{"type":"session.start","avatarId":"avatar_default","voiceId":"voice_default","kbId":"kb_default"}
```

```json
{"type":"playback.progress","utteranceId":"u_4a11c07335ce","spokenChars":18}
```

早期的 `audio.chunk` JSON/base64 消息已废弃，上行音频只能走媒体通道 `0x10` 二进制帧。

## 服务端 → 客户端

| type | 字段 | 说明 |
|---|---|---|
| `session.ready` | `sessionId`, `audioSampleRate`, `micSampleRate` | 控制连接建立后的第一条消息 |
| `asr.partial` | `text` | 实时识别中间结果，可多次出现 |
| `asr.final` | `text` | 最终识别结果 |
| `llm.delta` | `text` | 回复增量文本，不是累计全文 |
| `state` | `value` | `idle` / `listening` / `thinking` / `speaking` |
| `speak.start` | `utteranceId` | 开始播报 |
| `speak.stop` | `utteranceId`, `reason` | `reason`: `finished` / `interrupted` |
| `error` | `code`, `msg` | 结构化错误 |

`session.ready` 示例：

```json
{"type":"session.ready","sessionId":"s_7b6fbfe2a248","audioSampleRate":24000,"micSampleRate":16000}
```

## 错误码

| code | 当前状态 | 含义/客户端行为 |
|---|---|---|
| `BAD_MESSAGE` | 已使用 | 消息 JSON、类型或字段不合法；修正后可继续使用当前连接 |
| `ASR_TIMEOUT` | 已使用 | ASR 不可用或流异常；提示重说 |
| `LLM_TIMEOUT` | 已使用 | LLM 不可用或流异常；停止本轮回复 |
| `RENDER_BUSY` | 已使用 | TTS/render/媒体流水线异常；停止播放并提示重试 |
| `SESSION_EXPIRED` | 预留 | 会话过期；重新握手 |
| `CONTENT_BLOCKED` | 预留 | 内容策略拦截；展示安全提示 |

非法控制消息返回 `BAD_MESSAGE`，连接保持存活。当前没有通用 ack、请求序号或幂等键。

## 媒体通道二进制帧

每条 WebSocket 二进制消息恰好包含一个完整帧。大端序，无填充：

```text
[1B type][8B pts_us][4B length][payload]
```

头部为 13 字节，payload 最大 8 MiB，声明长度必须与实际长度完全一致。

| type | 方向 | 内容 |
|---|---|---|
| `0x01` | S→C | 音频 PCM，s16le 24kHz mono |
| `0x02` | S→C | 视频 H.264 关键帧（IDR） |
| `0x03` | S→C | 视频 H.264 非关键帧 |
| `0x04` | S→C | 视频解码器配置（SPS/PPS），首帧前下发 |
| `0x10` | C→S | 上行音频 PCM，s16le 16kHz mono，推荐 20ms/包 |

`pts_us` 是无符号 64 位微秒 PTS，音频与视频共用音频采样时间基。客户端以音频为主时钟：视频早于音频超过 40ms 时等待，晚于超过 80ms 时丢帧追赶。

上行格式错误或非 `0x10` 的帧会被忽略，不关闭媒体连接。收到 `speak.stop(reason=interrupted)` 后，客户端必须立即停止音频排期、清空视频队列并执行 `VideoDecoder.reset()`。
