# WebRTC 媒体迁移

- 状态：completed
- 负责人：项目团队
- 目标版本：待定
- 关联需求：FR-003、FR-005、FR-305、FR-306、FR-401
- 关联 ADR：ADR-0002

## 背景与目标

将浏览器媒体从 `/ws/media/{sessionId}` 迁移到 WebRTC，保留独立控制 WebSocket、全链路
流式处理、H.264 直通、可打断和应用层音画同步。

## 非目标

本次不引入 SFU，不把下游 ASR WebSocket 改为 WebRTC，不将媒体改造成 RTP Track，不实现
trickle ICE、ICE restart 或断线自动恢复。

## 设计与任务拆分

- 使用 HTTP SDP offer/answer 和配置化 ICE servers。
- 使用独立 audio/video DataChannel 与现有媒体 framing。
- 下行增加媒体代际，隔离打断后迟到帧。
- 替换前后端 Transport 实现并移除浏览器媒体 WebSocket 端点。
- 同步协议、需求、架构、部署和验收文档。

## 验证方案

- 后端完整 pytest 与 Ruff。
- 前端 `pnpm typecheck` 与 `pnpm build`。
- 真实浏览器、跨主机 UDP/TURN、GPU、首帧、打断和音画同步按 E2E 手册验证。

## 风险与回滚

主要风险是 UDP 被防火墙阻断、TURN 配置错误、非 trickle ICE 握手偏慢和 DataChannel
缓冲迟到。回滚需恢复 v0.2 媒体 WebSocket 的前后端实现与协议，不能只切换前端。

## 完成条件

代码、契约、配置与自动化检查一致；实机项明确保留为发布前门禁。

## 结果与沉淀

WebRTC DataChannel 媒体实现与代际隔离已落地，长期决策沉淀在 ADR-0002。
