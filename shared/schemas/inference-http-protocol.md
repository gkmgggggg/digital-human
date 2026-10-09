# 推理服务流协议 v0.6

> 状态：app 客户端及 ASR/TTS/render 服务端已实现<br>
> 完整字段与示例：[`docs/backend/api-reference.md`](../../docs/backend/api-reference.md)

本协议是 `services/app` 与推理服务之间的工程契约。所有流必须支持请求取消。ASR 与 render
使用全双工 WebSocket，LLM 与 TTS 使用 HTTP。HTTP chunk 和 WebSocket message 都不得被当作
业务帧边界，解析器必须支持任意拆包与粘包。

## 接口总览

| 服务 | 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|---|
| ASR | `WS` | `/v1/asr/stream` | 二进制 PCM 记录 | JSON 事件消息 |
| ASR | `POST` | `/v1/abort` | JSON | 响应体忽略 |
| LLM | `POST` | `/v1/chat/completions` | OpenAI 兼容 JSON | OpenAI 兼容 SSE |
| LLM | `POST` | `/v1/abort` | JSON | 响应体忽略 |
| TTS | `POST` | `/v1/tts/stream` | JSON | 原始 PCM 字节流 |
| TTS | `GET` | `/v1/voices/{voice_id}/preview` | 无 | 参考音频文件 |
| TTS | `POST` | `/v1/voices/{voice_id}/register` | 原始参考音频 | 注册结果 JSON |
| TTS | `POST` | `/v1/abort` | JSON | 响应体忽略 |
| render | `WS` | `/v1/render/stream` | JSON 控制 + 二进制 PCM | JSON 事件 + 二进制音视频记录 |
| render | `GET` | `/v1/avatars/{avatar_id}/preview` | 无 | 参考图片文件 |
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
  "max_tokens": 360,
  "chat_template_kwargs": {"enable_thinking": false},
  "metadata": {
    "sessionId": "s_7b6fbfe2a248",
    "utteranceId": "u_4a11c07335ce"
  }
}
```

响应为标准 SSE；app 读取 `choices[0].delta.content`，以 `data: [DONE]` 结束。
实时通话通过 `DH_LLM_ENABLE_THINKING=false` 禁用模型思考。app 仅处理 `content`，
因此结构化 `reasoning_content` 和其他响应字段不会进入业务链路；客户端不再对
`content` 执行额外的 thinking 标签过滤。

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

### `GET /v1/voices/{voice_id}/preview`

回放音色的参考音频，供 Admin 试听 TTS 服务自带的内置音色。响应是 `audio/*` 文件，
`Content-Type` 由实际素材决定。音色未注册、或注册了但没有本地素材（SFT 音色、配置漂移）
一律返回 404，不返回 5xx。这是低频的管理面接口，不参与实时链路。

### `POST /v1/voices/{voice_id}/register`

app 在 Admin 音色上传后异步调用。请求使用流式 `multipart/form-data`，`file` 是参考音频；
查询参数 `extension` 为 `.wav`、`.flac`、`.mp3` 或 `.m4a`，可选表单字段 `promptText` 最长
2000 字。填写文本时必须与参考音频逐字一致并按 zero-shot
注册；省略或留空时按 cross-lingual 注册。

tts-svc 在线提取并注册音色特征，随后原子持久化参考音频和音色配置。注册与实时推理使用同一
并发闸门，避免并发修改模型状态。成功返回：

```json
{"voiceId":"vo_4a11c07335ce","status":"ready","mode":"cross_lingual"}
```

重复 ID 返回 409；app 的至少一次 worker 在重启恢复时将其视为已完成。非法参数或模型拒绝
素材返回 422，超限返回 413。该接口是低频管理面接口，不改变实时 PCM 流协议。

### `POST /v1/abort`

```json
{"sessionId":"s_7b6fbfe2a248","utteranceId":"u_4a11c07335ce"}
```

## Render

### `POST /v1/avatars/{avatar_id}/prepare`

app 在 Admin 形象上传后异步调用。请求体是原始图片或视频字节流，使用
`Content-Type: application/octet-stream`；查询参数 `extension` 保留源文件扩展名。`avatar_id`
只能包含字母、数字、下划线和连字符。

```text
POST /v1/avatars/av_4a11c07335ce/prepare?extension=.mp4
```

app 根据形象的 `renderBackend` 将源文件发送到对应的独立 render 实例。MuseTalk 实例调用
LiveTalking MuseTalk v1.5 预处理器，生成 `full_imgs/`、`mask/`、`coords.pkl`、
`mask_coords.pkl` 和 `latents.pt`；FlashHead 实例只接受 PNG/JPG 参考图并生成原子化形象目录
与 manifest。只有对应后端的产物完整存在时才返回成功：

```json
{"avatarId":"av_4a11c07335ce","status":"ready"}
```

请求可长时间运行，但不得阻塞已有 WebSocket 媒体协程。app 必须在后台任务中调用，并将
失败或超时回写为资源 `failed`，不能把不完整目录标记为 `ready`。

### `GET /v1/avatars/{avatar_id}/preview`

回放形象的静态参考图，供 Admin 预览 render 服务自带的内置形象。MuseTalk 返回预处理产物
`full_imgs/` 的首帧，FlashHead 返回 manifest 指向的参考图；`avatar_id` 可用 `default`
别名指代该实例配置的默认形象。响应是 `image/*` 文件。形象不存在或产物缺帧返回 404，
`avatar_id` 不合法返回 422。这是低频的管理面接口，不参与实时链路。

### `WS /v1/render/stream`

查询：

```text
avatar_id=<avatar-id>&session_id=<session-id>&sample_rate=24000&format=s16le
```

连接生命周期与业务会话一致。被选中的 render 实例创建模型 session 和 H.264 编码器后先发送：

```json
{"type":"session.ready"}
```

渲染额度由活动连接占用，待机也不释放。额度已满时，服务接受 WebSocket 后以
`1013`、reason `render capacity exhausted` 关闭，app 将其识别为可重试的容量拒绝。
`DH_RENDER_MAX_CONCURRENCY` 默认 1；FlashHead 当前仅支持 1。

app 使用文本消息标记发言边界；两个边界之间发送的二进制消息是连续 s16le PCM，WebSocket
message 不代表 PCM 帧边界：

```json
{"type":"speech.start","utteranceId":"u_4a11c07335ce"}
{"type":"speech.end","utteranceId":"u_4a11c07335ce"}
{"type":"speech.interrupt","utteranceId":"u_4a11c07335ce"}
{"type":"session.end"}
```

`session.end` 终止整条连接。服务端先回收模型 session、后台线程和并发额度，再以
`1000` 关闭 WebSocket。app 先发 `session.end` 并等待服务端关闭，不能把主动发起
WebSocket 关闭后的握手完成当成容量已回收；超过下游超时后可以强制关闭。
建流等待 `session.ready` 时取消或失败，也必须回收已连接但尚未交付的 WebSocket。

render-svc 从连接就绪到 `session.end` 以固定帧率持续返回媒体记录。静默阶段只返回基础形象
视频；说话阶段同时返回与视频帧对齐的 PCM 和口型视频。解析器不得依赖 WebSocket message
与业务记录一一对应：

```text
[1B type][8B pts_us][4B payload_length][payload] ...
```

整数为大端，payload 最大 8 MiB。允许类型：

- `0x01`：24kHz 单声道 s16le 音频；
- `0x04`：视频配置；
- `0x02`：H.264 IDR；
- `0x03`：H.264 非关键帧。

`pts_us` 是从 render 会话起点开始单调递增的绝对媒体时间。发言输出完毕后服务返回：

```json
{"type":"speech.ended","utteranceId":"u_4a11c07335ce","finalPtsUs":2840000}
```

处理流内打断并清理在途语音后返回确认。app 必须等到确认再开放新的媒体代际：

```json
{"type":"speech.interrupted","utteranceId":"u_4a11c07335ce","interrupted":true}
```

打断不关闭 render 会话；下一视频帧必须是可独立解码的 IDR。流结束时不得残留不完整记录。

### `POST /v1/abort`

```json
{"sessionId":"s_7b6fbfe2a248","utteranceId":"u_4a11c07335ce"}
```

该接口等价于流内 `speech.interrupt`，用于独立取消路径；只终止当前发言，不关闭持续连接。

## 通用要求

- HTTP 流接口返回 2xx；WebSocket 流使用正常关闭表示完成。当前没有统一错误响应体 schema。
- abort 必须通过独立请求及时处理，不能排在长流响应之后。
- 推理服务不得持有需要在连接关闭后恢复的业务会话状态；render 可在活动 WebSocket 内维护编码器和媒体时间线。
- 请求取消、连接断开和 abort 后应立即释放 GPU、响应流及后台任务。
- 未知 SSE 事件可以忽略；格式损坏、超大或残缺业务帧必须终止当前下游流，不能污染后续记录。
