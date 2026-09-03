# 架构决策记录（ADR）

ADR 用于记录影响多个模块、长期维护成本较高或难以逆转的决定。已接受的 ADR 不应被直接覆写；改变决定时新增 ADR，并标记被替代关系。

## 状态

- `proposed`：讨论中，尚不能作为实现依据。
- `accepted`：已接受，代码和长期文档必须遵循。
- `deprecated`：不再建议用于新实现，但兼容性可能仍存在。
- `superseded`：已由另一份 ADR 替代。

## 索引

- [ADR-0001：采用文档驱动开发与分层文档结构](0001-document-driven-development.md)
- [ADR-0002：使用 WebRTC DataChannel 承载浏览器实时媒体](0002-webrtc-datachannel-media.md)
- [ADR-0003：按完整发言维持连续渲染与播放时间线](0003-continuous-utterance-media.md)
- [ADR-0004：会话级持续生成数字人视频](0004-session-continuous-avatar-video.md)
- [ADR-0005：Admin 控制面保留在 app 并使用单节点持久化](0005-admin-control-plane-in-app.md)
- [ADR-0006：渲染模型使用独立进程并由 app 按形象路由](0006-isolated-render-backends.md)
- [ADR-0007：MuseTalk 推理代码纳入本仓库 vendor 目录](0007-vendor-musetalk-runtime.md)
- [ADR-0008：服务自测通路使用 SSE 并复用生产推理客户端](0008-admin-debug-sse.md)

## 新建方式

复制 [`template.md`](template.md)，文件名使用 `NNNN-short-title.md`。至少记录背景、决定、后果和验证方式。
