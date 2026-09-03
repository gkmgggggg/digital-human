# ADR-0008：服务自测通路使用 SSE 并复用生产推理客户端

- 状态：accepted
- 日期：2026-09-03
- 决策者：后端与前端
- 关联需求：运维可观测性 —— 单独验证 ASR / LLM / TTS / render 是否可用及其延迟
- 被替代：无

## 背景

控制面此前唯一的诊断手段是 `GET /api/admin/services`，它只对四个下游打 `/health`。
探活能回答「进程在不在」，回答不了「ASR 认得出这句话吗」「TTS 首包要多久」
「渲染服务真的能出画面吗」。出故障时只能起一次完整对话会话，四个服务串在一条链路上，
无法定位是哪一段坏了、哪一段慢。

自测通路要满足三个约束：延迟测点必须是真实测量而非事后估算，因此中间事件要流式推送；
它要跑在已有的 admin 控制面里，因此必须服从 cookie + CSRF 双因子鉴权；
渲染自测要能看到真实画面，因此浏览器侧要拿到 H.264 帧并解码。

## 候选方案

**传输：SSE（`POST` + `StreamingResponse`）vs 新开一条 admin WebSocket。**
WebSocket 更适合传二进制，但浏览器的 `WebSocket` 构造器无法设置请求头，
带不了 `X-CSRF-Token`。走 WS 就必须新造一套「GET 换一次性 ticket、查询串携带、
Origin 校验、单次消费并过期」的鉴权面 —— 为一个调试页在控制面上扩大攻击面。
此外 WS 还要给 admin 加 `/ws` 代理，并另立一套 close code 约定来替代
`main.py` 中已有的 `/api/admin` 错误体映射。

**推理客户端：复用 `api/ws.py` 的 orchestrator 单例 vs 为调试端点新建一批客户端。**
新建客户端可以让面板覆盖模型名、思考开关等参数，但那样测的就不是生产实际在用的配置了。

**音频解码：后端引入解码依赖 vs 前端用 WebAudio 解码后上传裸 PCM。**
app 服务当前没有任何音频解码库（对上传的音色文件一向是原样透传给 tts-svc），
为一个调试端点拉进 soundfile/librosa/av 不划算。

## 决定

1. 四个调试端点一律 `POST` + `text/event-stream`。二进制载荷（TTS 的 PCM、
   render 的 H.264 帧）以 base64 放进 SSE 的 `data`。
2. 直接复用 orchestrator 单例持有的 `asr` / `llm` / `tts` / `render` 客户端，
   调试端点**不得**调用它们的 `close()`（所有权属于 orchestrator）。
3. 音频解码放在浏览器：管理页用 `decodeAudioData` + `OfflineAudioContext`
   解成 16kHz 单声道再上传。后端只认裸 s16le PCM 与 PCM WAV。
4. 浏览器侧的媒体构件（`AudioPlayer` / `VideoRenderer` / `SyncClock` /
   `AudioCapture`）从 `web/client/src/media/` 提升到 `web/packages/shared/src/media/`，
   由对话客户端与管理后台共用，以 `@dh/shared/media` 子路径导出。

适用范围仅限管理后台的运维自测。用户侧实时对话链路不受影响，仍走控制 WebSocket +
WebRTC DataChannel。

## 后果

**收益。** 鉴权、错误体、代理配置全部零改动；自测跑的就是生产同一批客户端与同一份配置，
因此「自测通过但线上不通」这类假阳性被排除；前端媒体代码只有一份实现。

**成本与风险。**

- 流一旦开始 HTTP 状态就是 `200`，中途失败只能以 `error` 事件表达。
  调用方必须处理前置 HTTP 错误与流内错误两层，只看状态码会把下游故障误判成成功。
- base64 带来约 33% 膨胀：render 约 405 KB/s，一次 6 秒探针约 3.2 MB。
  内网工具，接受；若将来要长时间录制则需重新评估。
- LLM 的 `model` / `enable_thinking` / `reasoning_effort` 是构造期参数，
  面板不可覆盖，只在 `meta` 回显。这是为「跑的是生产配置」付出的代价。
- 后端不解 mp3/m4a。直接用 curl 的调用者会收到 422，错误消息中指明改用管理页或先转 WAV。
- 提升 media 模块后，worklet 必须经 Vite 的 `?url` 解析，且要显式关闭内联
  （见下节），否则 admin 的 `base: '/admin/'` 会取到错误路径。

**后续义务。** 渲染自测占用真实 GPU，因此设单并发闸门（第二个请求 `409`），
`meta` 回显当前真实会话数，四个端点都写审计。调试探针的会话 id 用 `dbg_` /
`dbgu_` 前缀，与真实会话的 `s_` / `u_` 隔离，使其 abort 不可能打到线上会话。

## 验证

- `services/app/tests/test_admin_debug.py`：鉴权（401/403）、事件顺序、
  ASR 分帧为 640 字节 @16kHz、48k WAV 被重采样、下游 `ServiceError` 表现为
  **HTTP 200 + `error` 事件**、TTS 奇数 chunk 不产生奇数长度载荷、
  render 帧映射与 `close()` 被调用、404/409/422 前置错误、审计落库。
- 取消路径不走 HTTP（TestClient 的断开语义不可靠），直接对生成器
  `aclose()` 并断言 render 会话被关闭、feeder 被取消、闸门被释放。
- `services/app/tests/test_pcm.py`：RIFF 块遍历、奇数块对齐填充、立体声下混、
  48k→16k 重采样、裸 PCM 奇数字节拒绝。
- `web/admin/src/sse.test.ts`：任意位置拆包、心跳注释、无结尾空行的尾块、
  FormData 不设 `Content-Type`、前置失败抛 `ApiError`。
- `pnpm -r build` 后核对 `web/admin/dist/assets/` 中 worklet 的引用路径带
  `/admin/` 前缀，`web/client/dist/assets/` 中不带 —— 这是 `?url` 方案成立的证据。
- 首帧延迟、音画漂移、`VIDEO_CONFIG` 能否被浏览器 `VideoDecoder.configure` 接受，
  只能实机 GPU 验证，见发布记录中的验收清单。

### 附：worklet 内联问题

`mic-worklet.js` 只有 1.7 KB，低于 Vite 默认的 4 KB 内联阈值，`?url` 会把它变成
`data:text/javascript` URI。`AudioWorklet.addModule()` 在严格 CSP 下会拒绝 data: 源，
因此两个 app 的 `vite.config.ts` 都显式关闭了该文件的内联。
