# 推理服务流协议 v0.3

> 状态：app 客户端及 ASR/TTS/render 服务端已实现<br>
> 完整字段与示例：[`docs/backend/api-reference.md`](../../docs/backend/api-reference.md)

本协议是 `services/app` 与无状态推理服务之间的工程契约。所有流必须支持请求取消。ASR 使用全双工 WebSocket；其他服务使用 HTTP。HTTP chunk 和 WebSocket message 都不得被当作业务帧边界，解析器必须支持任意拆包与粘包。

## 接口总览

| 服务 | 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|---|
| ASR | `WS` | `/v1/asr/stream` | 二进制 PCM 记录 | JSON 事件消息 |
| ASR | `POST` | `/v1/abort` | JSON | 响应体忽略 |
| LLM | `POST` | `/v1/chat/completions` | OpenAI 兼容 JSON | OpenAI 兼容 SSE |
| LLM | `POST` | `/v1/abort` | JSON | 响应体忽略 |
| TTS | `POST` | `/v1/tts/stream` | JSON | 原始 PCM 字节流 |
| TTS | `POST` | `/v1/abort` | JSON | 响应体忽略 |
| render | `WS` | `/v1/render/stream` | 二进制 PCM 消息 | 二进制自描述媒体记录消息 |
| render | `POST` | `/v1/abort` | JSON | 响应体忽略 |

路径表以默认配置的最终 URL 表示。LLM 客户端实际使用配置基址加 `/chat/completions` 或 `/abort`；默认基址以 `/v1` 结尾。

## ASR

### `WS /v1/asr/stream`

查询：

```text
session_id=<session-id>&sample_rate=16000&format=s16le
```

连接建立后，app 持续发送二进制消息。消息内容由连续记录组成，整数均为大端；当前 app 每条消息发送一条完整记录，但服务端解析不得依赖 WebSocket message 边界：

```text
[8B pts_us][4B payload_length][PCM payload] ...
```

PCM 为 s16le、16kHz、单声道。输入自然结束时发送文本控制消息：

```json
{"type":"input.end"}
```

服务端以一条 WebSocket 文本消息返回一个 JSON 事件：

```json
{"type":"vad.start"}
{"type":"asr.partial","text":"你"}
{"type":"asr.final","text":"你好"}
```

事件类型为 `vad.start`、`vad.end`、`asr.partial`、`asr.final`。客户端断开 WebSocket 即取消当前流；`POST /v1/abort` 保留给显式跨连接取消。

### `POST /v1/abort`

```json
{"sessionId":"s_7b6fbfe2a248"}
```

## LLM

### `POST /v1/chat/completions`

使用 OpenAI Chat Completions 兼容协议：

```json
{
  "model": "Qwen3-14B-AWQ",
  "messages": [{"role":"user","content":"你好"}],
  "stream": true,
  "max_tokens": 240,
  "chat_template_kwargs": {"enable_thinking": false},
  "metadata": {
    "sessionId": "s_7b6fbfe2a248",
    "utteranceId": "u_4a11c07335ce"
  }
}
```

响应为标准 SSE；app 读取 `choices[0].delta.content`，以 `data: [DONE]` 结束。
实时通话默认通过 `DH_LLM_ENABLE_THINKING=false` 禁用模型思考。结构化
`reasoning_content` 不进入业务链路；若兼容服务仍把思考作为
`<think>...</think>` 写入 `content`，app 会在字幕、历史、分句和 TTS 前流式过滤。

### `POST /v1/abort`

```json
{"sessionId":"s_7b6fbfe2a248","utteranceId":"u_4a11c07335ce"}
```

## TTS

### `POST /v1/tts/stream`

请求 JSON：

```json
{
  "text": "你好。",
  "voiceId": "voice_default",
  "sessionId": "s_7b6fbfe2a248",
  "utteranceId": "u_4a11c07335ce",
  "sampleRate": 24000,
  "format": "s16le"
}
```

请求包含 `Accept: application/octet-stream`。响应为 24kHz、单声道、s16le PCM；HTTP chunk 只用于传输，不表示音频帧边界。完整流字节数必须为偶数。

### `POST /v1/abort`

```json
{"sessionId":"s_7b6fbfe2a248","utteranceId":"u_4a11c07335ce"}
```

## Render

### `WS /v1/render/stream`

查询：

```text
avatar_id=<avatar-id>&session_id=<session-id>&utterance_id=<utterance-id>&sample_rate=24000&format=s16le
```

连接建立后，app 持续发送二进制 s16le PCM 消息。一个 utterance 的所有 TTS 分句必须按序
写入同一个连接；WebSocket message 不代表 PCM 帧边界。输入自然结束时发送文本消息：

```json
{"type":"input.end"}
```

render-svc 同时返回二进制媒体记录。解析器不得依赖 WebSocket message 与业务记录一一对应：

```text
[1B type][8B relative_pts_us][4B payload_length][payload] ...
```

整数为大端，payload 最大 8 MiB。允许类型：

- `0x04`：视频配置；
- `0x02`：H.264 IDR；
- `0x03`：H.264 非关键帧。

`relative_pts_us` 相对于当前完整 utterance 起点，app 转换为会话输出时间基。流结束时不得残留不完整记录。

### `POST /v1/abort`

```json
{"sessionId":"s_7b6fbfe2a248","utteranceId":"u_4a11c07335ce"}
```

## 通用要求

- HTTP 流接口返回 2xx；WebSocket 流使用正常关闭表示完成。当前没有统一错误响应体 schema。
- abort 必须通过独立请求及时处理，不能排在长流响应之后。
- 推理服务不得持有需要跨请求恢复的业务会话状态。
- 请求取消、连接断开和 abort 后应立即释放 GPU、响应流及后台任务。
- 未知 SSE 事件可以忽略；格式损坏、超大或残缺业务帧必须终止当前下游流，不能污染后续记录。
