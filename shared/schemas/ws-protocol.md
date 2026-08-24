# WebSocket 消息协议 v0.2

**双通道设计**：

| 通道 | 端点 | 帧类型 | 内容 |
|---|---|---|---|
| 控制通道 | `/ws/control` | 文本 JSON | 本文档定义的消息 |
| 媒体通道 | `/ws/media` | 二进制 | 上行 PCM / 下行 H.264 + PCM，格式见文末 |

分两条连接的原因：媒体通道持续高频传输，若与控制通道复用，一个大视频帧会阻塞其后的 `interrupt` 信号，**打断延迟会被媒体流拖垮**。

## 客户端 → 服务端

| type | 字段 | 说明 |
|---|---|---|
| `session.start` | avatarId, voiceId, kbId | 开启会话 |
| `audio.chunk` | seq, data | ~~base64 PCM~~ **已废弃**，音频改走媒体通道二进制帧 |
| `text.input` | text | 文本输入（无麦场景） |
| `interrupt` | — | 手动打断 |
| `session.end` | — | 结束会话 |

## 服务端 → 客户端

| type | 字段 | 说明 |
|---|---|---|
| `asr.partial` | text | 实时识别中间结果 |
| `asr.final` | text | 识别最终结果 |
| `llm.delta` | text | 回复字幕流（逐 token） |
| `state` | value | `idle` / `listening` / `thinking` / `speaking` |
| `speak.start` | utteranceId | 开始播报 |
| `speak.stop` | utteranceId, reason | reason: `finished` / `interrupted` |
| `error` | code, msg | 见错误码表 |

## 错误码

| code | 含义 | 客户端行为 |
|---|---|---|
| `ASR_TIMEOUT` | 识别超时 | 提示重说 |
| `LLM_TIMEOUT` | 生成超时 | 播放兜底话术 |
| `RENDER_BUSY` | 渲染资源不足 | 排队提示 |
| `SESSION_EXPIRED` | 会话过期 | 重新握手 |
| `CONTENT_BLOCKED` | 内容审核拦截 | 播放安全话术 |

---

## 媒体通道二进制帧格式

大端序，无填充：

```
[1B type][8B pts_us][4B length][payload...]
```

| type | 方向 | 内容 |
|---|---|---|
| `0x01` | S→C | 音频 PCM，s16le 24kHz mono |
| `0x02` | S→C | 视频 H.264 **关键帧**（IDR） |
| `0x03` | S→C | 视频 H.264 非关键帧 |
| `0x04` | S→C | 视频解码器配置（SPS/PPS），首帧前下发一次 |
| `0x10` | C→S | 上行音频 PCM，s16le 16kHz mono，20~40ms/包 |

**pts_us**：微秒级 PTS，音频与视频共用同一时间基（音频采样时钟）。

**同步规则**（客户端）：音频为主时钟；视频帧早于音频 >40ms 则等待，晚于 >80ms 则丢帧追赶。

**打断**：收到控制通道 `speak.stop(reason=interrupted)` 后，立即停止全部音频排期、清空视频队列、`VideoDecoder.reset()`。
