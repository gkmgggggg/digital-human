# 管理后台服务自测

> 状态：已完成仓库实现与自动化验证，等待目标 GPU 实机验收<br>
> 日期：2026-09-03<br>
> 成果：[v0.2.4 发布记录](../docs/release-notes/0.2.4-service-self-test.md)、
> [ADR-0008](../docs/architecture/decisions/0008-admin-debug-sse.md)

## 问题

控制面此前唯一的诊断手段是 `GET /api/admin/services` 的 `/health` 探活。它能回答
「进程在不在」，回答不了「ASR 认得出这句话吗」「TTS 首包要多久」「渲染真的能出画面吗」。
出故障时只能起一次完整对话会话，四个服务串在一条链路上，无法定位是哪一段坏了、哪一段慢。

## 已实施的方案

在管理后台新增「服务自测」页，对 ASR / LLM / TTS / render 分别跑一次真实推理。

**后端**（`services/app/src/dh_app/api/admin_debug.py`，前缀 `/api/admin/debug`）

- 四个 `POST` 端点返回 `text/event-stream`，事件为 `meta` / `metric` / `counters` /
  `error` / `done` 加各服务专属事件。延迟测点测到即发，不等跑完。
- 复用 `api/ws.py` 的 orchestrator 单例持有的推理客户端，不新建也不 `close()`。
- 三条收尾路径（正常 / `ServiceError` / 取消）统一收口，`finally` 的 await 全部
  `CancelScope(shield=True)`。
- 渲染自测单并发信号量；会话 id 用 `dbg_` / `dbgu_` 前缀与真实会话隔离；四端点写审计。
- `media/pcm.py` 提供 RIFF 解析、下混、numpy 线性重采样与分帧，未引入新依赖。

**共享包**：`web/client/src/media/` 的四个模块与 worklet 提升到
`web/packages/shared/src/media/`，以 `@dh/shared/media` 子路径导出（不进根导出）。

**前端**：`web/admin/src/sse.ts` 手写 SSE 解析（`EventSource` 带不了 CSRF），
`pages/debug/` 下一个页面四个 tab；TTS 与渲染面板复用生产播放器与视频渲染器，
ASR 面板复用生产麦克风采集器。

## 实施中发现并解决的问题

- **worklet 被内联成 data URI。** `mic-worklet.js` 只有 1.7 KB，低于 Vite 默认的 4 KB
  内联阈值，`?url` 会把它变成 `data:text/javascript`，而 `addModule()` 在严格 CSP 下
  拒绝 data: 源。两个 app 的 `vite.config.ts` 都显式关闭了该文件的内联。
- **admin 的显式 `types` 数组屏蔽了 `@types/dom-webcodecs` 的自动包含。**
  `VideoRenderer.ts` 加三斜线引用解决（不受 `types` 数组影响）。
- **client 移走唯一的测试文件后 `vitest run` 退出码为 1。** 加 `--passWithNoTests`。

## 未做的部分

- 渲染自测不支持上传音频驱动：静音驱动已覆盖「把渲染器从 TTS 依赖里隔离出来」的目的，
  再加 multipart 会让接口签名变丑，诊断价值增量很低。需要时再补。
- LLM 面板不能覆盖 `model` / `enable_thinking`：它们是客户端构造期参数。
  代价换来的是「跑的就是生产配置」。若将来要横向对比多个模型，需引入一次性
  `LLMClient` 并共享 httpx client。
- 后端不解 mp3/m4a（管理页已在浏览器侧解码，只影响直接用 curl 的调用者）。

## 待验收

见 [v0.2.4 发布记录](../docs/release-notes/0.2.4-service-self-test.md)的验证范围一节，
核心是四个服务在目标 GPU 上的真实延迟指标、`VIDEO_CONFIG` 能否被浏览器
`VideoDecoder.configure` 接受、页面关闭后渲染会话是否确实被回收，
以及 https 环境下 worklet 从 `/admin/assets/` 的加载。
