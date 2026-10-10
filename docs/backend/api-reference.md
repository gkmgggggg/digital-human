# 后端接口参考

> 状态：当前实现基线<br>
> 版本：app v0.2.0 / 浏览器传输 v0.6 / 推理流协议 v0.5<br>
> 最后复核：2026-09-02<br>
> 实现：`services/app/src/dh_app/`

本文覆盖当前仓库中的全部后端接口：app 对浏览器开放的 HTTP/WebSocket/WebRTC 接口，以及 app 调用 ASR、LLM、TTS、render 的内部流接口。

## 1. 实现状态与约定

| 范围 | 状态 | 说明 |
|---|---|---|
| `services/app` HTTP/WebSocket/WebRTC | 已实现并有自动化测试 | 当前可运行后端；WebRTC 待真实网络验收 |
| ASR/LLM/TTS/render 客户端 | 已实现并有 mock 测试 | app 侧请求和流解析已实现 |
| ASR 服务端 | 协议网关、测试和容器部署已实现 | 实现位于 `services/asr-svc` |
| TTS 服务端 | 协议网关、测试和容器部署已实现 | 目标 GPU 构建、模型输出与延迟尚待实机验证 |
| render 服务端 | WebSocket 协议网关、测试和原生 MuseTalk/NVENC 后端已实现 | 目标 GPU 长回复与延迟尚待实机验证 |
| LLM 服务端 | 使用 vLLM/OpenAI 兼容服务 | 仓库只保存部署说明 |
| RAG | 未实现 | 当前没有可调用路由 |
| 管理后台 API | 已实现 | 鉴权、资源、人设、会话与审计；推理处理器仍待接入 |

接口字段的权威契约仍是：

- 浏览器控制与媒体协议：[`shared/schemas/ws-protocol.md`](../../shared/schemas/ws-protocol.md)
- 推理服务流协议：[`shared/schemas/inference-http-protocol.md`](../../shared/schemas/inference-http-protocol.md)
- 媒体 framing：后端 `media/framing.py` 与前端 `types/framing.ts`

除非部署层另行配置，app 默认监听 `http://0.0.0.0:18080`。当前没有鉴权、租户或权限校验；CORS 也允许任意 origin，只适合开发和受控内网，生产暴露前必须补齐安全边界。

## 2. 接口总览

### 2.1 app 对外接口

| 方法/协议 | 路径 | 用途 | 状态 |
|---|---|---|---|
| `GET` | `/health` | 进程健康与当前会话数 | 已实现 |
| WebSocket | `/ws/control` | 会话、状态、字幕、打断 | 已实现 |
| `POST` | `/api/webrtc/offer/{session_id}` | WebRTC 非 trickle SDP offer/answer | 已实现 |
| `GET/POST/...` | `/api/admin/*` | 管理后台鉴权、资源、会话、设置和审计 | 已实现 |
| `POST` | `/api/admin/debug/{asr,llm,tts,render}` | 服务自测：对单个推理服务跑一次真实请求，SSE 回推事件与延迟测点 | 已实现 |
| `GET/HEAD` | `/openapi.json` | FastAPI 自动生成的 HTTP OpenAPI | 框架自动提供 |
| `GET/HEAD` | `/docs` | Swagger UI | 框架自动提供 |
| `GET/HEAD` | `/docs/oauth2-redirect` | Swagger UI OAuth2 回调辅助页 | 框架自动提供，当前业务未使用 OAuth2 |
| `GET/HEAD` | `/redoc` | ReDoc | 框架自动提供 |

OpenAPI 不描述控制 WebSocket 消息与 DataChannel 二进制 framing；完整接口应以本文及 schema 为准。

### 2.2 app 调用的内部接口

| 服务 | 方法 | 路径 | 流方向 |
|---|---|---|---|
| ASR | `WS` | `/v1/asr/stream` | PCM 二进制消息 ↔ JSON 事件消息 |
| ASR | `POST` | `/v1/abort` | 取消请求 |
| LLM | `POST` | `/v1/chat/completions` | JSON → OpenAI SSE token 流 |
| LLM | `POST` | `/v1/abort` | 取消请求 |
| TTS | `POST` | `/v1/tts/stream` | JSON → PCM 字节流 |
| TTS | `GET` | `/v1/voices/{voice_id}/preview` | 参考音频文件（管理面） |
| TTS | `POST` | `/v1/voices/{voice_id}/register` | 在线注册音色（管理面） |
| TTS | `POST` | `/v1/abort` | 取消请求 |
| render | `WS` | `/v1/render/stream` | 发言控制/PCM ↔ 持续 PCM/H.264 媒体流 |
| render | `GET` | `/v1/avatars/{avatar_id}/preview` | 参考图片文件（管理面） |
| render | `POST` | `/v1/abort` | 取消请求 |

路径由配置的服务基址与客户端相对路径拼接。默认 `DH_LLM_ENDPOINT=http://127.0.0.1:18001/v1`，因此 LLM 客户端的 `/chat/completions` 和 `/abort` 最终分别为 `/v1/chat/completions`、`/v1/abort`。

render 接口有两个部署实例：MuseTalk（`DH_RENDER_ENDPOINT`，默认 `:19004`）与 FlashHead
（`DH_FLASHHEAD_RENDER_ENDPOINT`，默认 `:19005`）。两者实现同一套 render 接口，app 按形象的
`renderBackend` 经 `Settings.render_endpoint_for()` 选择基址，接口路径与帧格式不随后端变化。
详见 [ADR-0006](../architecture/decisions/0006-isolated-render-backends.md)。

## 3. HTTP 接口

### 3.1 `GET /health`

返回 app 进程状态和注册表中的控制会话数量。它只证明 app 事件循环可响应，不探测 ASR、LLM、TTS、render、GPU 或媒体链路。

响应：`200 application/json`

```json
{
  "status": "ok",
  "sessions": 2
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | string | 当前固定为 `ok` |
| `sessions` | integer | 当前控制会话注册数，最小为 0 |

示例：

```bash
curl http://127.0.0.1:18080/health
```

### 3.2 管理后台 API

管理 API 统一位于 `/api/admin`。除登录外均要求 `dh_admin_session` HttpOnly Cookie；
POST、PUT、PATCH、DELETE 还必须在 `X-CSRF-Token` 中携带登录或会话查询返回的 token。
错误统一为 `code`、`message`、可选 `fieldErrors` 和 `requestId`。

| 范围 | 端点 |
|---|---|
| 鉴权 | `/auth/login`、`/auth/logout`、`/auth/session` |
| 总览 | `/overview`、`/services` |
| 资源 | `/avatars`、`/voices`、`/knowledge-bases`、知识库 `/documents` |
| 人设 | `/personas`、`/personas/versions`、`/personas/{id}`、`/personas/{id}/publish` |
| 会话 | `/sessions`、`/sessions/{id}` |
| 治理 | `/defaults`、`/settings`、`/jobs`、`/audit-logs` |

列表响应使用 `page`、`pageSize`、`total`、`items`，`pageSize` 最大为 100。形象、音色和
文档上传使用 multipart；源文件预览由鉴权端点 `/assets/{resource_id}/content` 提供。
内置资源（`external=true`）自己不持有文件，素材归推理服务所有：同一端点会回源到
render-svc 或 tts-svc 的预览接口取回。资源对象用 `previewUrl` 给出预览地址、
`previewMimeType` 给出 MIME；上传资源是原文件的确切类型，内置资源只能给到 `image/*`
或 `audio/*` 大类，确切格式由回源响应决定。知识库没有可回放素材，两个字段都为 `null`。
形象上传后进入 `processing`，app 后台任务调用对应 render-svc 完成预处理；成功后自动变为
`ready`，失败时为 `failed/AVATAR_PREPROCESSING_FAILED`。音色上传后同样进入 `processing`，
后台任务调用 tts-svc 在线注册，成功为 `ready`，失败为
`failed/VOICE_REGISTRATION_FAILED`。知识库仍保持 `blocked/PROCESSOR_NOT_CONFIGURED`。
非 `ready` 资源不能设为新会话默认值。
会话文本只从升级后开始记录，默认保留 30 天；原始音视频永不落库。

`GET /api/admin/sessions/{id}` 保留 `turns`、`events`，增加 `rounds`（按轮次顺序）：

| 字段 | 内容 |
|---|---|
| `utteranceId` / `turnIds` | 发言标识 / 关联原有文本记录的 ID 数组；未关联文本仍保留在 `turns` |
| `inputType` | `voice`、`text`、`welcome`、`unknown`（旧记录或缺失来源） |
| `status` | `in_progress`、`completed`、`interrupted`、`error`、`ended`（结束且无完整终态） |
| `baseline` | `{event, occurredAt}` 或 null；语音为 `vad_end`，文本为 `input_received`，欢迎语为 `welcome_started` |
| `metrics` | `{stage, durationMs, cumulativeMs, state}[]`；数值为毫秒整数，缺失为 null，0 是有效值 |

指标 `stage` 依次为 `asr_final`、`llm_first_delta`、`first_segment_ready`、
`tts_request_started`、`tts_first_pcm`、`render_first_audio`、`render_first_video`。
分段起点依次为 VAD 结束、LLM 请求、LLM 首字、首句就绪、首次 TTS 请求、TTS 首块、
TTS 首块；累计均从本轮 baseline 到该项终点，不能相加。渲染指标包含 PCM 缓冲与传输。
语音 VAD 归属不明时累计全部留空，下游仍可有独立分段值。

`state` 为 `measured`（分段已采集，累计仍可能缺失）、`pending`（该轮运行中且终点未到）、
`not_applicable`（文本/欢迎语跳过 ASR，欢迎语跳过 LLM/首句等待）、`not_collected`
（旧记录、缺失打点或无效时间差）。终态不保留 pending，完整历史文本仍可展示。
时间差仅使用事件发生时捕获的会话相对单调时间，不从历史 UTC 时间差估算。
旧事件名 `speaking_started` 保留，含义为“合成启动”，不是实际发声。

人设版本列表支持 `page`/`pageSize` 服务端分页，响应额外提供当前 `published` 版本，确保翻页时
仍能展示线上生效内容。未发布草稿可通过 `PATCH /personas/{id}` 编辑名称、系统提示词和欢迎语，
也可通过 `DELETE /personas/{id}` 永久删除。为保持版本快照语义，已发布版本不可编辑或删除；
管理界面编辑已发布版本时会基于其内容另存新草稿，确认后再发布新版本。

形象资源管理使用以下端点：

| 方法 | 路径 | 行为 |
|---|---|---|
| `GET` | `/avatars` | 分页查询未删除形象；`page`/`pageSize` 分页，`search` 按名称或 ID 筛选，`renderBackend` 按 `musetalk` / `flashhead` 检索 |
| `POST` | `/avatars` | multipart 上传素材并创建形象；字段为 `name`、`description`、`renderBackend`、`file` |
| `PATCH` | `/avatars/{resource_id}` | 修改 `name`、`description` 或 `enabled`；默认形象不可停用 |
| `DELETE` | `/avatars/{resource_id}` | 软删除非内置、非默认形象，并立即从列表及预览端点隐藏 |
| `GET` | `/assets/{resource_id}/content` | 以原 MIME 类型鉴权返回图片或视频，用于后台内预览；内置资源回源下游取回素材，下游不可用返回 503，下游无此素材返回 404 |

#### 通用资源端点与别名关系

`/avatars` 和 `/voices` 不是独立实现，而是通用资源端点 `/resources/{kind}` 的别名：
两者的处理函数直接委托给同一组 `list_resources` / `upload_resource` / `patch_resource` /
`delete_resource`。因此校验、分页、审计、默认绑定保护和软删除语义在专用路径与通用路径上完全一致。

| 方法 | 路径 | 行为 |
|---|---|---|
| `GET` | `/resources/{kind}` | 分页查询该类未删除资源；`kind` 取 `avatar`、`voice` 或 `knowledge`。`page`/`pageSize`、`search`、`renderBackend` 语义同 `/avatars` |
| `POST` | `/resources/{kind}` | multipart 上传并创建资源；`kind` 仅接受 `avatar` 与 `voice`，`knowledge` 由 `/knowledge-bases` 创建 |
| `PATCH` | `/resources/{kind}/{resource_id}` | 修改 `name`、`description` 或 `enabled`；默认绑定资源不可停用（409） |
| `DELETE` | `/resources/{kind}/{resource_id}` | 软删除；默认绑定资源（409）与内置资源 `external=true`（409）不可删除 |

通用路径比别名多暴露两项能力：`kind=knowledge` 的查询，以及上传音色时的 `referenceText`
与 `authorized` 表单字段（`POST /voices` 已固定传入这两项，`POST /avatars` 则固定不传）。
上传校验按 `kind` 分支：音色必须 `authorized=true`，否则 422；FlashHead 形象只接受
PNG/JPG 参考图，否则 422。

管理后台前端当前只调用别名路径。新增管理客户端时优先使用别名，语义更窄且与后台一致；
通用路径用于需要按 `kind` 参数化的场景。

### 3.3 管理后台调试 API

对**单个**推理服务跑一次真实推理，用于定位「哪一段不通、哪一段慢」。
`GET /api/admin/services` 只做 `/health` 探活，回答不了这类问题。

实现：`services/app/src/dh_app/api/admin_debug.py`，前缀 `/api/admin/debug`。
鉴权与 `/api/admin` 其余写接口完全一致（会话 cookie + `X-CSRF-Token`）。

| 方法 | 路径 | 请求体 |
|---|---|---|
| `POST` | `/debug/asr` | multipart：`file` + `sampleRate`(默认 16000) + `frameMs`(默认 20) + `realtime`(默认 true) |
| `POST` | `/debug/llm` | JSON：`{text, systemPrompt?, history?}` |
| `POST` | `/debug/tts` | JSON：`{text, voiceId, sampleRate?}` |
| `POST` | `/debug/render` | JSON：`{avatarId, source: "tts"\|"silence", text?, voiceId?, silenceSeconds?}` |

#### 响应：`text/event-stream`

响应头带 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no`（后者用于阻止 nginx 缓冲；
被缓冲的话「流式」会退化成跑完一次性到达，延迟测点也就失去意义）。
超过 10 秒无事件时补一行 `: ping` 注释作心跳。

四个端点共用的事件：

| event | data |
|---|---|
| `meta` | `{sessionId, utteranceId?, service, endpoint, params}`，握手后立即发出 |
| `metric` | `{name, valueMs}`，**测到即发**，不等整个请求跑完 |
| `counters` | 该服务的汇总计数，紧接在最后一个 `metric` 之后 |
| `error` | `{code, message, service, retryable}` |
| `done` | `{ok, durationMs, metrics}`，下游清理完成后发送，`durationMs` 包含清理耗时 |

各服务专属事件与测点：

| 服务 | 事件 | 测点（`metric.name`） |
|---|---|---|
| asr | `asr.event` `{type, text, atMs}` | `asr.first_event` `asr.vad_start` `asr.first_partial` `asr.first_final` `asr.total` |
| llm | `llm.delta` `{text, atMs}` | `llm.first_token` `llm.total` |
| tts | `tts.audio` `{b64, bytes, ptsUs, atMs}` | `tts.first_chunk` `tts.total` |
| render | `render.frame` `{kind, ptsUs, bytes, b64, atMs}`、`render.speechEnded` | `render.session_ready` `tts.first_chunk` `render.first_config` `render.first_video` `render.first_audio` `render.speech_ended` `render.total` |

`render.frame.kind` 取 `audio` / `config` / `key` / `delta`，对应 framing 的
`AUDIO` / `VIDEO_CONFIG` / `VIDEO_KEY` / `VIDEO_DELTA`。

`/debug/llm` 是纯探针：不注入线上的口播长度约束、也不发 `max_tokens`，
模型自然结束，看到的是原始输出，长度与格式都可能超出实时通话链路的表现
（`meta.params.speechConstraintsInjected` 恒为 `false`）。
线上的两级长度限制见 §8.1。

#### 二进制载荷用 base64

TTS 的 PCM 与 render 的 H.264 帧都以 base64 放在 SSE 的 `data` 里。
render 默认约 2 Mbps 视频加 384 kbps 音频，base64 后约 405 KB/s，一次 6 秒探针约 3.2 MB ——
内网运维工具，这个膨胀可以接受。

选 SSE 而不是新开一条 WebSocket，是因为浏览器的 `WebSocket` 构造器无法设置请求头，
走 WS 就得为 admin 的 cookie+CSRF 控制面另造一套 ticket 鉴权。详见
[ADR 0008](../architecture/decisions/0008-admin-debug-sse.md)。

#### 双层错误语义（重要）

- **流开始之前**失败按普通 admin 接口返回：`401`/`403`/`404`/`409`/`413`/`422`，
  响应体是 `{code, message, requestId}`。
- **流开始之后** HTTP 状态已经是 `200`，任何失败只能以 `error` 事件出现在流里，
  且不会再发 `done`。

调用方必须同时处理这两层，只看 HTTP 状态码会把下游故障误判成成功。

#### 其他约定

- 会话 id 形如 `dbg_<hex12>`，utterance 为 `dbgu_<hex12>`。与真实会话的 `s_` / `u_`
  前缀天然隔离，调试探针的 abort 打不到线上会话。
- 渲染自测有**单并发闸门**：已有一次在跑或正在回收下游资源时返回 `409`；
  流开始时的竞争用 `error.code=CONFLICT` 表达，不再发送 `done`。闸门在下游清理后释放。
  `meta.params.liveSessions` 回显当前真实会话数，用于判断首帧指标是否被 GPU 争抢污染。
- 下游以 `1013 render capacity exhausted` 拒绝建流时，发送
  `error.code=RENDER_BUSY`、`retryable=true`，提示等待上次自测回收或结束占用该后端的
  对话会话。默认 render 并发额度为 1，待机连接也占用额度；FlashHead 必须保持单会话。
  正常收尾发送 `session.end` 并等待 render-svc 清理后关闭连接，等待上限复用
  `DH_DOWNSTREAM_TIMEOUT_S`，超时强制关闭。建流期间取消也执行同样的连接回收。
  `render.total` 仍只度量探针事件处理，不包含收尾等待。
- 四个端点都写审计（`debug.asr.run` / `debug.llm.run` / `debug.tts.run` /
  `debug.render.run`，`objectType="debug"`）—— 它们真实消耗 GPU。
- `POST /debug/asr` 只接受裸 s16le PCM 与 PCM WAV。管理页会先用浏览器的 WebAudio
  把 mp3/m4a/ogg 解码重采样成 16kHz 单声道再上传，所以这个限制只对直接用 curl
  的调用者可见。
- LLM 的 `model` / `enable_thinking` / `reasoning_effort` 是客户端构造期参数，
  调试接口只在 `meta` 回显、不可覆盖：自测跑的就是生产同一批客户端与同一份配置。
- 上限：TTS 60 秒、render 30 秒，超出即停止并在 `counters.truncated` 标记。

## 4. 控制 WebSocket

### 4.1 连接与生命周期

连接地址：

```text
ws://<host>:18080/ws/control
```

服务端接受连接后立即创建会话，并首先发送 `session.ready`。客户端从该消息取得 `sessionId`
与 ICE 配置，再完成 WebRTC SDP 协商。推荐顺序：

```text
连接 /ws/control
  ← session.ready
创建 audio/video DataChannel
POST /api/webrtc/offer/{sessionId}
设置 SDP answer，等待 WebRTC connected
  → session.start
  ← state(listening)
  → 麦克风媒体帧或 text.input
```

控制连接断开时，服务端取消该会话的 ASR/回复任务、关闭媒体资源并从注册表移除会话。控制通道只接受 UTF-8 JSON 文本消息；二进制媒体不能发到此连接。

当前实现没有强制 `session.start` 必须早于 `text.input`，但客户端不得依赖这一实现细节。稳定契约要求先完成 `session.ready`、媒体连接和 `session.start`。

### 4.2 客户端 → 服务端消息

所有消息都使用 `type` 作为判别字段。

#### `session.start`

写入本次会话的形象、音色和知识库选择，并将状态切换为 `listening`。

```json
{
  "type": "session.start",
  "avatarId": "default",
  "voiceId": "voice_default",
  "kbId": "kb_default"
}
```

| 字段 | 类型 | 必填 | 默认值 |
|---|---|---|---|
| `type` | `session.start` | 是 | — |
| `avatarId` | string | 否 | `default` |
| `voiceId` | string | 否 | `voice_default` |
| `kbId` | string | 否 | `kb_default` |

当前资源服务和 RAG 尚未完整接入，ID 会保存在会话中并传给已接入的 TTS/render 链路，但不代表对应资源一定存在。

服务端随后发送：

```json
{"type":"state","value":"listening"}
```

#### `text.input`

提交无麦文本，跳过 ASR 并进入 LLM→TTS→render 流水线。

```json
{"type":"text.input","text":"请介绍一下这个系统"}
```

| 字段 | 类型 | 约束 |
|---|---|---|
| `type` | `text.input` | 固定值 |
| `text` | string | 1～500 个字符；服务端执行前会去除首尾空白 |

若已有回复任务在运行，新输入会先打断旧回复。有效输入通常先触发 `state(thinking)`，随后产生 `llm.delta`、`speak.start` 和媒体帧。

#### `interrupt`

手动打断当前 thinking/speaking 回复。

```json
{"type":"interrupt"}
```

服务端会同步清空待发媒体、取消回复任务、用代际号作废迟到产物，并异步调用 LLM/TTS/render 的 abort。若已进入 speaking，会发送 `speak.stop(reason=interrupted)`；随后状态回到 `listening`。空闲时发送此消息是安全的，但没有确认响应。

#### `playback.progress`

报告当前发言已实际播出的字符数，用于打断后只把用户听到的内容写入历史。

```json
{
  "type": "playback.progress",
  "utteranceId": "u_4a11c07335ce",
  "spokenChars": 18
}
```

#### `playback.finished`

客户端收到正常 `speak.stop` 后继续接收并播放当前媒体代际；音频播放到 `finalPtsUs` 后发送：

```json
{"type":"playback.finished","utteranceId":"u_4a11c07335ce"}
```

服务端只接受当前等待排空发言的确认，随后提交完整助手历史并切回 `listening`。迟到或重复确认会被忽略。

| 字段 | 类型 | 约束 |
|---|---|---|
| `type` | `playback.progress` | 固定值 |
| `utteranceId` | string | 必须是最近 `speak.start` 的 ID |
| `spokenChars` | integer | ≥ 0 |

服务端只接受当前发言的进度，旧 `utteranceId` 的迟到消息会被忽略。此消息没有确认响应。客户端应按实际文本播放进度上报，不能用音频 chunk 数代替字符数。

#### `session.end`

请求结束并回收会话。

```json
{"type":"session.end"}
```

当前没有 `session.ended` 确认消息。客户端发送后应主动关闭控制 WebSocket、
`RTCPeerConnection` 和 DataChannel，并释放麦克风、AudioContext 和解码器。

### 4.3 服务端 → 客户端消息

#### `session.ready`

控制连接建立后的第一条消息。

```json
{
  "type": "session.ready",
  "sessionId": "s_7b6fbfe2a248",
  "audioSampleRate": 24000,
  "micSampleRate": 16000,
  "transport": "webrtc",
  "iceServers": []
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `sessionId` | string | `s_` 前缀的会话 ID；用于 WebRTC 信令路径 |
| `audioSampleRate` | integer | 下行 PCM 采样率，默认 24000 Hz |
| `micSampleRate` | integer | 上行 PCM 采样率，默认 16000 Hz |
| `transport` | `webrtc` | 当前固定媒体传输 |
| `iceServers` | array | 传给 `RTCPeerConnection` 的 STUN/TURN 配置；默认空数组 |

#### `state`

服务端权威会话状态。前端不得自行推断并覆盖它。

```json
{"type":"state","value":"thinking"}
```

| 值 | 含义 |
|---|---|
| `idle` | 已创建但未开始，或正在回收 |
| `listening` | 接收用户输入 |
| `thinking` | LLM 生成中，尚未开始播报 |
| `speaking` | TTS/render 与播放阶段 |

典型路径为 `idle → listening → thinking → speaking → listening`。错误或打断可以从 `thinking/speaking` 回到 `listening`。

#### `asr.partial` / `asr.final`

```json
{"type":"asr.partial","text":"帮我查"}
```

```json
{"type":"asr.final","text":"帮我查询今天的安排"}
```

`partial` 可多次出现，仅用于实时展示；`final` 表示本轮最终识别文本，并触发回复流水线。空白 final 不会向前端转发。

#### `llm.delta`

```json
{"type":"llm.delta","text":"今天"}
```

每条消息包含本次增量文本，不是累计全文。客户端按到达顺序拼接。服务端对单轮长度有两级限制：
`DH_MAX_REPLY_CHARS`（默认 120）是写进 system prompt 的软目标，`DH_REPLY_HARD_LIMIT_CHARS`
是编排层真正执行的硬截断，留空或 0 时按软目标的 1.5 倍推导（默认 180）。

#### `speak.start`

```json
{"type":"speak.start","utteranceId":"u_4a11c07335ce","mediaGeneration":3}
```

首个可合成分句开始处理时发送。`utteranceId` 用于关联播放进度和取消；
`mediaGeneration` 指定浏览器本轮唯一允许播放的下行媒体代际。

#### `media.start`

```json
{"type":"media.start","mediaGeneration":4}
```

会话启动和每次打断恢复后发送，用于开放持续视频的媒体代际。它不表示数字人正在说话；
客户端在 listening 和 thinking 状态也应继续接收、解码和绘制该代际的视频。

#### `speak.stop`

```json
{
  "type": "speak.stop",
  "utteranceId": "u_4a11c07335ce",
  "reason": "finished",
  "finalPtsUs": 2840000
}
```

`reason` 只能是：

- `finished`：媒体生产完成，必须携带 `finalPtsUs`；客户端继续播放到该位置，不立即清队列；
- `interrupted`：用户或新输入中断。客户端必须立即停止音频排期、清空视频队列并重置解码器。

#### `error`

```json
{
  "type": "error",
  "code": "BAD_MESSAGE",
  "msg": "消息格式不符合协议"
}
```

| 错误码 | 当前来源 | 建议客户端行为 |
|---|---|---|
| `BAD_MESSAGE` | JSON 无效、未知 `type`、字段类型或约束错误 | 修正消息；连接仍保持 |
| `ASR_TIMEOUT` | ASR 网络、协议或流处理异常 | 提示重说或检查 ASR |
| `LLM_TIMEOUT` | LLM 网络、HTTP 或流处理异常 | 展示失败并回到监听 |
| `RENDER_BUSY` | TTS/render 异常、媒体未连接或流水线异常 | 停止播放并提示稍后重试 |
| `SESSION_EXPIRED` | 已定义，当前 app 尚未发送 | 预留：重新创建会话 |
| `CONTENT_BLOCKED` | 已定义，当前 app 尚未发送 | 预留：展示安全提示 |

错误码名称反映客户端兼容契约，不一定精确等于根因。例如当前 TTS 错误也映射为 `RENDER_BUSY`。

### 4.4 控制通道校验行为

- 非法 JSON 或不符合 Pydantic 模型的消息返回 `BAD_MESSAGE`，不会关闭连接。
- `text.input.text` 超过 500 字、为空字符串或 `spokenChars < 0` 均属于坏消息。
- 当前模型默认忽略未声明的额外 JSON 字段；客户端不应依赖这一行为。
- 当前没有应用层 ack、请求序号、幂等键或重放保护。

## 5. WebRTC 信令与媒体

### 5.1 SDP 信令

```http
POST /api/webrtc/offer/{session_id}
Content-Type: application/json

{"type":"offer","sdp":"v=0\\r\\n..."}
```

`session_id` 来自 `session.ready.sessionId`。服务端创建 aiortc PeerConnection、设置远端
offer、完成本地 ICE gathering，并返回：

```json
{"type":"answer","sdp":"v=0\\r\\n..."}
```

未知会话返回 404，非 offer 类型返回 422，非法 SDP 返回 400。当前没有独立鉴权，持有
session ID 即可尝试协商；生产环境必须补充会话归属校验。信令使用非 trickle ICE，浏览器
应在 POST 前等待本地 ICE gathering 完成。

| 环境变量 | 默认值 | 说明 |
|---|---:|---|
| `DH_WEBRTC_ICE_SERVERS` | `[]` | `RTCIceServer` JSON 数组；TURN 应使用短期凭据 |
| `DH_WEBRTC_CONNECT_TIMEOUT_S` | `10` | 两个 DataChannel 就绪超时 |
| `DH_WEBRTC_AUDIO_QUEUE_SIZE` | `250` | 服务端音频应用队列帧数 |
| `DH_WEBRTC_VIDEO_QUEUE_SIZE` | `120` | 服务端视频应用队列帧数 |
| `DH_WEBRTC_AUDIO_BUFFER_BYTES` | `65536` | SCTP 音频发送缓冲高水位 |
| `DH_WEBRTC_VIDEO_BUFFER_BYTES` | `524288` | SCTP 视频发送缓冲高水位 |

### 5.2 DataChannel 与二进制帧格式

PeerConnection 包含两个由浏览器创建的部分可靠有序 DataChannel：`audio` 双向传输 PCM，
`video` 仅下行传输 H.264。每条上行二进制消息包含一个基础帧：

```text
[1B type][8B pts_us][4B length][payload]
```

下行消息在基础帧前增加 4 字节大端 `media_generation`：

```text
[4B media_generation][1B type][8B pts_us][4B length][payload]
```

所有整数使用大端序，无填充。基础头部固定 13 字节，下行封装头共 17 字节。

| 偏移 | 长度 | 字段 | 类型/约束 |
|---:|---:|---|---|
| 0 | 1 | `type` | 无符号 8 位帧类型 |
| 1 | 8 | `pts_us` | 无符号 64 位微秒 PTS |
| 9 | 4 | `length` | 无符号 32 位 payload 长度 |
| 13 | `length` | `payload` | 最大 8 MiB |

`length` 必须与基础帧的实际 payload 字节数完全一致。DataChannel message 边界就是应用帧
边界；render WebSocket 下行同样允许业务记录跨消息拆包、粘包。

### 5.3 帧类型

| type | 方向/通道 | payload | PTS |
|---|---|---|---|
| `0x01` AUDIO | 服务端→客户端 `audio` | s16le、24kHz、单声道 PCM | 会话输出时间基 |
| `0x02` VIDEO_KEY | 服务端→客户端 `video` | H.264 IDR | 会话输出时间基 |
| `0x03` VIDEO_DELTA | 服务端→客户端 `video` | H.264 非关键帧 | 会话输出时间基 |
| `0x04` VIDEO_CONFIG | 服务端→客户端 `video` | 解码器配置 SPS/PPS | 当前固定为 0 |
| `0x10` MIC_AUDIO | 客户端→服务端 `audio` | s16le、16kHz、单声道 PCM | 麦克风采样时间基 |

客户端上行只允许 `0x10`。格式错误、长度错误、未知类型或其他方向的帧会被记录并忽略，连接保持存活。当前服务端不会进一步校验上行 PCM 是否确为 16kHz、单声道或 20ms 对齐。

### 5.4 PTS 与同步

- `pts_us` 单位为微秒，音频和视频共享同一时间基。
- 上行推荐每 20ms 一帧：16kHz × 20ms × 1 channel × 2 bytes = 640 bytes。
- 下行以音频为主时钟；视频早于音频超过 40ms 时等待，晚于超过 80ms 时丢帧追赶。
- render 返回从会话连接起点单调递增的绝对 PTS，app 不再按分句或发言换算时间基。
- 没有排期音频时，客户端使用 AudioContext 墙钟维持视频时间；有音频时切回音频 PTS 主时钟。
- 长会话中应使用整数/BigInt 处理 64 位 PTS，避免浮点累计漂移。

### 5.5 背压与打断隔离

音频和视频发送队列默认分别为 250/120 帧，视频软阈值 30、硬阈值 90。超过软阈值后
可以丢弃 `VIDEO_DELTA`；配置和关键帧不主动丢弃。队列满且无可驱逐帧时，新帧可能被
拒绝。打断先暂停转发，等待 render 清空当前语音和在途输出的确认，再推进媒体代际并发送
`media.start`；客户端只播放最新开放代际，因此已经进入 SCTP 缓冲的旧媒体不会串入下一轮。

### 5.6 Python 编码示例

```python
import struct

MIC_AUDIO = 0x10
pts_us = 20_000
pcm = b"\x00\x00" * 320
frame = struct.pack(">BQI", MIC_AUDIO, pts_us, len(pcm)) + pcm
```

## 6. 完整会话时序

```mermaid
sequenceDiagram
    participant C as 浏览器
    participant A as app
    participant S as ASR
    participant L as LLM
    participant T as TTS
    participant R as render

    C->>A: WS /ws/control
    A-->>C: session.ready(sessionId, sample rates, ICE servers)
    C->>A: POST WebRTC SDP offer
    A-->>C: SDP answer
    C->>A: audio/video DataChannel open
    C->>A: session.start
    A->>R: WS /v1/render/stream（会话级持续连接）
    R-->>A: session.ready + VIDEO_CONFIG + 持续静默视频
    A-->>C: media.start + 持续视频
    A-->>C: state(listening)
    C->>A: audio DC: MIC_AUDIO frames
    A->>S: WS /v1/asr/stream
    A->>S: binary PCM records
    S-->>A: asr.partial / asr.final JSON
    A-->>C: asr.partial / asr.final
    A-->>C: state(thinking)
    A->>L: POST /v1/chat/completions
    L-->>A: SSE deltas
    A-->>C: llm.delta
    A-->>C: state(speaking) + speak.start(mediaGeneration)
    A->>T: POST /v1/tts/stream
    T-->>A: PCM stream
    A->>R: speech.start + 流式 PCM + speech.end
    R-->>A: 对齐的 AUDIO / VIDEO + speech.ended
    A-->>C: audio/video DC: AUDIO / VIDEO frames
    A-->>C: speak.stop(finished, finalPtsUs)
    C->>A: playback.finished
    A-->>C: state(listening)
```

## 7. ASR 内部接口

默认基址：`DH_ASR_ENDPOINT=http://127.0.0.1:19001`

### 7.1 `WS /v1/asr/stream`

查询参数：

| 参数 | 类型 | app 当前值 | 说明 |
|---|---|---|---|
| `session_id` | string | 当前 session ID | 必填 |
| `sample_rate` | integer | 默认 16000 | 必填 |
| `format` | string | `s16le` | 必填，当前只支持该值 |

连接建立后，app 发送二进制消息。内容是连续自描述记录，不可用 WebSocket message 边界代替记录边界：

```text
[8B pts_us][4B payload_length][PCM payload] ...
```

整数为大端序。PCM 为 s16le、16kHz、单声道。

当前 app 每条消息发送一条完整记录。输入自然结束时发送文本控制消息
`{"type":"input.end"}`。客户端断开连接时服务端立即关闭对应 FunASR 流。

服务端每条 WebSocket 文本消息包含一个 JSON 事件：

```json
{"type":"vad.start"}
{"type":"asr.partial","text":"你好"}
{"type":"asr.final","text":"你好，请介绍一下"}
```

支持的 `type`：

| 类型 | `text` | app 行为 |
|---|---|---|
| `vad.start` | 可省略 | thinking/speaking 时触发自动打断 |
| `vad.end` | 可省略 | 当前解析但不产生额外动作 |
| `asr.partial` | string | 转发为控制消息 |
| `asr.final` | string | 转发并启动回复；空白文本忽略 |

未知事件被忽略，非对象 JSON 被视为协议错误。

### 7.2 `POST /v1/abort`

```json
{"sessionId":"s_7b6fbfe2a248"}
```

ASR 客户端提供该接口契约，但当前回复打断不会终止持续的会话级 ASR 流；ASR 流通常随会话关闭而取消。

## 8. LLM 内部接口

默认基址：`DH_LLM_ENDPOINT=http://127.0.0.1:18001/v1`

### 8.1 `POST /chat/completions`

最终默认 URL 为 `/v1/chat/completions`。请求兼容 OpenAI Chat Completions：

```json
{
  "model": "Qwen3-14B-AWQ",
  "messages": [
    {"role":"system","content":"你是一名简洁、自然的中文数字人助手。\n\n语音回复必须遵守以下要求：总长度不得超过 120 个字符（含标点）；只输出适合直接朗读的自然语言；不要输出 emoji、颜文字、Markdown、列表符号、代码、网址或其他 TTS 难以合成的内容。"},
    {"role":"user","content":"你好"}
  ],
  "stream": true,
  "max_tokens": 360,
  "chat_template_kwargs": {"enable_thinking": false},
  "reasoning_effort": "none",
  "metadata": {
    "sessionId": "s_7b6fbfe2a248",
    "utteranceId": "u_4a11c07335ce"
  }
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `model` | string | `DH_LLM_MODEL` |
| `messages` | array | system prompt（自动追加长度与可朗读性约束）+ 最近会话历史 |
| `stream` | boolean | 固定为 `true` |
| `max_tokens` | integer | `max(64, 硬截断上限 × 2)`；默认硬截断 180，故为 360 |
| `chat_template_kwargs.enable_thinking` | boolean | `DH_LLM_ENABLE_THINKING`；默认 `false`，实时通话关闭思考 |
| `reasoning_effort` | string | 可选；仅在 `DH_LLM_REASONING_EFFORT` 非空时发送 |
| `metadata.sessionId` | string | 链路关联 ID |
| `metadata.utteranceId` | string | 发言关联 ID |

响应为 OpenAI 兼容 SSE：

```text
data: {"choices":[{"delta":{"content":"你"}}]}

data: {"choices":[{"delta":{"content":"好"}}]}

data: [DONE]

```

app 只读取 `choices[0].delta.content`，空 choices、无 content、结构化
`reasoning_content` 和其他字段会被忽略。实时通话设置
`DH_LLM_ENABLE_THINKING=false`，客户端不再对 `content` 执行额外的 thinking 标签
过滤。`DH_LLM_REASONING_EFFORT=none` 可作为新版 vLLM 的兼容补充；空值表示不发送
该字段。LLM 客户端会根据
`DH_MAX_REPLY_CHARS` 向 system prompt 追加语音输出约束，要求模型控制字符数，
并避免 emoji、颜文字、Markdown、代码、网址等不适合直接交给 TTS 的内容；
编排层仍保留字符数硬截断作为兜底，截断位置由 `DH_REPLY_HARD_LIMIT_CHARS` 决定，
默认比软目标高 50%。硬截断直接砍在字符中间且残句仍会送 TTS，因此长度应主要由
提示词软目标控制，硬截断只用于防止模型跑飞。

### 8.2 `POST /abort`

基于默认基址，最终 URL 为 `/v1/abort`。

```json
{
  "sessionId": "s_7b6fbfe2a248",
  "utteranceId": "u_4a11c07335ce"
}
```

## 9. TTS 内部接口

默认基址：`DH_TTS_ENDPOINT=http://127.0.0.1:19003`

### 9.1 `POST /v1/tts/stream`

请求：`application/json`

```json
{
  "text": "你好，很高兴见到你。",
  "voiceId": "voice_default",
  "sessionId": "s_7b6fbfe2a248",
  "utteranceId": "u_4a11c07335ce",
  "sampleRate": 24000,
  "format": "s16le"
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `text` | string | 分句后的单段可朗读文本 |
| `voiceId` | string | 会话选择的音色 ID |
| `sessionId` | string | 会话 ID |
| `utteranceId` | string | 发言 ID；多个分句可共享 |
| `sampleRate` | integer | 默认 24000 |
| `format` | string | 固定为 `s16le` |

请求头包含 `Accept: application/octet-stream`。响应是 24kHz、单声道、s16le 原始 PCM 字节流。HTTP chunk 边界没有业务含义，app 会拼接奇数字节边界；流最终总长度必须是偶数，否则视为无效 PCM。

### 9.2 `GET /v1/voices/{voice_id}/preview`

回放音色的参考音频，供 Admin 试听 TTS 服务自带的内置音色。响应是 `audio/*` 文件，
`Content-Type` 由实际素材决定；zero-shot 音色回放其 `promptWav`。音色未注册、或注册了
但没有本地素材（SFT 音色、配置漂移）一律返回 404。低频管理面接口，不参与实时链路。

### 9.3 `POST /v1/voices/{voice_id}/register`

请求使用流式 `multipart/form-data`：`file` 为参考音频，`promptText` 为最长 2000 字的选填
字段；查询参数 `extension` 保留 `.wav`、`.flac`、`.mp3` 或 `.m4a` 扩展名。填写参考文本时
走 zero-shot 且文本必须与音频逐字一致；留空时走 cross-lingual。成功后返回 `voiceId`、
`status=ready` 和实际 `mode`，并原子持久化音频及 `voices.json`。

app worker 采用至少一次提交；若 app 在 TTS 已落盘、但本地状态尚未回写时重启，重复 ID 的
409 被视为该任务已经完成。其他 4xx/5xx 会回写 `failed/VOICE_REGISTRATION_FAILED`。

### 9.4 `POST /v1/abort`

```json
{
  "sessionId": "s_7b6fbfe2a248",
  "utteranceId": "u_4a11c07335ce"
}
```

## 10. render 内部接口

MuseTalk 默认基址为 `DH_RENDER_ENDPOINT=http://127.0.0.1:19004`；FlashHead 默认基址为
`DH_FLASHHEAD_RENDER_ENDPOINT=http://127.0.0.1:19005`。app 使用形象资源的
`renderBackend` 选择实例，两者实现相同接口。

### 10.1 `WS /v1/render/stream`

查询参数：

| 参数 | 类型 | app 当前值 |
|---|---|---|
| `avatar_id` | string | 会话选择的形象 ID |
| `session_id` | string | 当前会话 ID |
| `sample_rate` | integer | 默认 24000 |
| `format` | string | `s16le` |

连接与浏览器会话同生命周期。render 实例完成所选模型 session 和编码器初始化后先发送
`{"type":"session.ready"}`，随后固定帧率输出静默基础视频。发言使用 `speech.start`、二进制
s16le PCM 和 `speech.end`；多个 TTS 分句按序写入同一发言，消息边界没有 PCM 业务含义。

二进制下行消息由连续媒体记录组成：

```text
[1B type][8B pts_us][4B payload_length][payload] ...
```

允许的响应类型：

| type | 内容 |
|---|---|
| `0x01` | 与当前视频帧 PTS 对齐的 24kHz s16le PCM |
| `0x04` | 视频解码器配置 SPS/PPS |
| `0x02` | H.264 IDR |
| `0x03` | H.264 非关键帧 |

app 解析器支持媒体记录跨 WebSocket message 拆包和粘包。单帧 payload 最大 8 MiB；流结束时存在残缺记录会被视为协议错误。未知 type 会导致解析错误。

`pts_us` 是 render 会话的绝对媒体时间。正常发言输出完成后返回 `speech.ended` 和最终音频
PTS，但视频继续输出。流内 `speech.interrupt` 返回 `speech.interrupted` 确认；打断后连接保留，
下一视频帧强制为 IDR。完整控制消息定义见推理流协议 v0.5。

### 10.2 `GET /v1/avatars/{avatar_id}/preview`

回放形象的静态参考图，供 Admin 预览 render 服务自带的内置形象。MuseTalk 返回预处理产物
`full_imgs/` 的首帧，FlashHead 返回 manifest 指向的参考图；`avatar_id` 可用 `default`
别名指代该实例配置的默认形象。响应是 `image/*` 文件。形象不存在或产物缺帧返回 404，
`avatar_id` 不合法返回 422。低频管理面接口，不参与实时链路。

### 10.3 `POST /v1/abort`

```json
{
  "sessionId": "s_7b6fbfe2a248",
  "utteranceId": "u_4a11c07335ce"
}
```

该请求只打断当前发言，不关闭会话级 render WebSocket。

## 11. 下游通用错误与取消语义

- 正常流接口必须返回 2xx；非 2xx 会成为 `ServiceError`，日志最多读取响应体前 300 字节。
- `429` 和 `5xx` 被标记为可重试，其他 HTTP 错误标记为不可重试；当前编排层没有自动重试。
- SSE 解析不依赖 HTTP chunk 边界，支持多行 `data:`、注释行和尾部无空行事件。
- abort 必须走独立连接/请求路径，不能排在长响应之后。
- app 并发调用 LLM、TTS、render abort；取消请求的网络错误被吞掉，不能阻塞本地打断。
- 当前没有统一的下游错误响应 JSON schema，服务端实现可返回诊断文本，但不得包含密钥或用户原始媒体。

## 12. 兼容性与变更规则

以下内容属于跨端或跨进程契约，不能静默修改：

- WebSocket 消息 `type`、字段名、必填性和约束；
- 帧类型数值、13 字节头部、大端序和 PTS 微秒单位；
- PCM 的采样率、声道和 s16le 格式；
- render 会话绝对 PTS、发言最终 PTS 与浏览器同步方式；
- 控制/媒体双通道和独立 abort 路径。

变更这些接口时，必须在同一变更中同步：

1. `shared/schemas/` 权威协议；
2. 后端 Pydantic/framing/客户端实现；
3. `web/packages/shared/` TypeScript 类型和 framing；
4. 后端与前端测试；
5. 本接口参考、相关 ADR 和发布记录。

## 13. 当前未提供的接口

仓库中没有以下可调用后端 API：

- 会话 REST CRUD；
- 形象、音色、知识库管理 API；
- RAG 查询 API；
- 登录、鉴权、权限和审计 API；
- 指标、追踪查询或管理 API；
- 文件上传、模型管理或离线任务 API。

这些能力出现在产品需求或路线图中时均属于待实现项，不应由客户端提前依赖。
