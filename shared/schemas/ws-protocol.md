# WebSocket 消息协议 v0.1

音视频走 WebRTC 轨道，**不走** WebSocket。本协议只传信令、文本与状态。

## 客户端 → 服务端

| type | 字段 | 说明 |
|---|---|---|
| `session.start` | avatarId, voiceId, kbId | 开启会话 |
| `audio.chunk` | seq, data | PCM 16k mono 20ms，base64。仅无 WebRTC 的降级通道使用 |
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
