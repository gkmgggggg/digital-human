# 推理服务 HTTP 流协议 v0.1

本协议是 `services/app` 与无状态推理服务之间的工程契约。所有流都必须支持请求取消；
`POST /v1/abort` 必须使用独立连接处理，不能排在推理响应之后。

## ASR

`POST /v1/asr/stream?session_id=...&sample_rate=16000&format=s16le`

- 请求 `Content-Type: application/x-dh-pcm-stream`
- 每条请求记录：`[8B pts_us][4B payload_length][PCM payload]`，整数均为大端
- 响应 `text/event-stream`
- SSE JSON 类型：`vad.start`、`vad.end`、`asr.partial`、`asr.final`
- 文本事件格式：`{"type":"asr.partial","text":"..."}`

## LLM

使用 OpenAI 兼容的 `POST /v1/chat/completions`，`stream=true`。响应为标准 SSE，
结束标记为 `data: [DONE]`。

## TTS

`POST /v1/tts/stream`

- JSON 请求包含 `text`、`voiceId`、`sessionId`、`utteranceId`、`sampleRate`、`format`
- 响应 `application/octet-stream`，内容为 24kHz、单声道、s16le PCM
- HTTP chunk 只用于传输，客户端不得假设 chunk 与音频帧边界一致

## Render

`POST /v1/render/stream?avatar_id=...&session_id=...&utterance_id=...&sample_rate=24000`

- 请求为原始 s16le PCM chunked 流
- 响应 `application/x-dh-media-stream`
- 响应由连续媒体记录组成，记录格式与 WebSocket 下行一致：
  `[1B type][8B relative_pts_us][4B payload_length][payload]`
- 允许类型：`0x04` 视频配置、`0x02` H.264 IDR、`0x03` H.264 非关键帧
- `relative_pts_us` 相对于当前 TTS 分句起点，app 会转换为会话输出时间基

## 取消

ASR/TTS/render 使用 `POST /v1/abort`；LLM 使用 OpenAI 服务基址下的
`POST /abort`。请求体包含 `sessionId`，发言阶段另含 `utteranceId`。
