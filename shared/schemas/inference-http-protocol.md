# 推理服务 HTTP 流协议 v0.1

> 状态：app 客户端已实现；ASR/TTS/render 服务端仍以契约为主<br>
> 完整字段与示例：[`docs/backend/api-reference.md`](../../docs/backend/api-reference.md)

本协议是 `services/app` 与无状态推理服务之间的工程契约。所有流必须支持请求取消。HTTP chunk 不等于业务帧边界，解析器必须支持任意拆包与粘包。

## 接口总览

| 服务 | 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|---|
| ASR | `POST` | `/v1/asr/stream` | 自描述 PCM 记录流 | SSE |
| ASR | `POST` | `/v1/abort` | JSON | 响应体忽略 |
| LLM | `POST` | `/v1/chat/completions` | OpenAI 兼容 JSON | OpenAI 兼容 SSE |
| LLM | `POST` | `/v1/abort` | JSON | 响应体忽略 |
| TTS | `POST` | `/v1/tts/stream` | JSON | 原始 PCM 字节流 |
| TTS | `POST` | `/v1/abort` | JSON | 响应体忽略 |
| render | `POST` | `/v1/render/stream` | 原始 PCM 字节流 | 自描述媒体记录流 |
| render | `POST` | `/v1/abort` | JSON | 响应体忽略 |

路径表以默认配置的最终 URL 表示。LLM 客户端实际使用配置基址加 `/chat/completions` 或 `/abort`；默认基址以 `/v1` 结尾。

## ASR

### `POST /v1/asr/stream`

查询：

```text
session_id=<session-id>&sample_rate=16000&format=s16le
```

请求头：

```http
Content-Type: application/x-dh-pcm-stream
Accept: text/event-stream
```

请求体由连续记录组成，整数均为大端：

```text
[8B pts_us][4B payload_length][PCM payload] ...
```

PCM 为 s16le、16kHz、单声道。响应 `data` 必须是 JSON 对象，支持：

```text
event: vad.start
data: {"type":"vad.start"}

data: {"type":"asr.partial","text":"你"}

data: {"type":"asr.final","text":"你好"}

```

事件类型为 `vad.start`、`vad.end`、`asr.partial`、`asr.final`。JSON 的 `type` 优先于 SSE `event` 字段。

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
  "metadata": {
    "sessionId": "s_7b6fbfe2a248",
    "utteranceId": "u_4a11c07335ce"
  }
}
```

响应为标准 SSE；app 读取 `choices[0].delta.content`，以 `data: [DONE]` 结束。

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

### `POST /v1/render/stream`

查询：

```text
avatar_id=<avatar-id>&session_id=<session-id>&utterance_id=<utterance-id>&sample_rate=24000&format=s16le
```

请求头：

```http
Content-Type: application/octet-stream
Accept: application/x-dh-media-stream
```

请求体为原始 s16le PCM 字节流。响应由连续媒体记录组成：

```text
[1B type][8B relative_pts_us][4B payload_length][payload] ...
```

整数为大端，payload 最大 8 MiB。允许类型：

- `0x04`：视频配置；
- `0x02`：H.264 IDR；
- `0x03`：H.264 非关键帧。

`relative_pts_us` 相对于当前 TTS 分句起点，app 转换为会话输出时间基。流结束时不得残留不完整记录。

### `POST /v1/abort`

```json
{"sessionId":"s_7b6fbfe2a248","utteranceId":"u_4a11c07335ce"}
```

## 通用要求

- 流接口返回 2xx；当前没有统一错误响应体 schema。
- abort 必须通过独立请求及时处理，不能排在长流响应之后。
- 推理服务不得持有需要跨请求恢复的业务会话状态。
- 请求取消、连接断开和 abort 后应立即释放 GPU、响应流及后台任务。
- 未知 SSE 事件可以忽略；格式损坏、超大或残缺业务帧必须终止当前下游流，不能污染后续记录。
