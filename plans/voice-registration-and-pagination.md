# 音色自动注册与分页

> 状态：completed  
> 日期：2026-09-01

## 目标

- 创建音色时参考文本可选；填写时按 zero-shot 注册，留空时按 cross-lingual 注册。
- app 在音色上传后异步提交到 tts-svc，按结果回写资源和处理任务状态。
- tts-svc 在线注册音色并原子持久化参考音频与 `voices.json`，重启后仍可用。
- 音色管理列表使用服务端分页，并覆盖翻页与回到第一页的前端测试。

## 非目标

- 不自动转写参考音频。
- 不改变实时 TTS PCM、打断或媒体协议。
- 不实现知识库处理器。

## 关联需求与设计

- 产品需求：FR-308、FR-502。
- 控制面：`docs/architecture/admin-control-plane.md`。
- 推理协议：`shared/schemas/inference-http-protocol.md`。

## 风险

- 无参考文本模式的音色相似度和发音稳定性需在目标 GPU 上听感验收。
- 在线注册会短暂占用 TTS 推理容量；必须与实时合成使用同一并发闸门。
- 配置与音频必须原子落盘，避免容器重启后丢失已注册音色。

## 验证

- `services/tts-svc`: `uv run pytest`、`uv run ruff check .`。
- `services/app`: `uv run pytest`、`uv run ruff check .`。
- `web`: `pnpm typecheck`、相关 Vitest、`pnpm build`。
- 尚需目标 GPU 验证在线注册、重启恢复、听感和注册期间实时请求延迟。

## 完成条件

- 有/无参考文本的上传均能进入 `processing` 并最终回写 `ready` 或稳定失败码。
- ready 音色能立即通过 `voiceId` 合成，重启 tts-svc 后仍存在。
- 音色列表可服务端翻页，搜索后回到第一页。
- 长期文档和配置示例与实现一致；正式发布时再写发布记录。

## 结果与沉淀

- app 与 tts-svc 已打通流式 multipart 注册和至少一次任务恢复。
- 有文本使用 zero-shot，无文本使用 cross-lingual；两种路径均有自动化覆盖。
- 音色列表沿用统一资源服务端分页，新增音色页翻页和可选字段表单测试。
- app 115 项、tts-svc 13 项、Admin 23 项测试通过；Ruff、TypeScript 类型检查和生产构建通过。
- 本机缺少 Docker CLI，未执行 compose 解析；目标 GPU 听感、重启恢复和注册期间延迟仍待验收。
