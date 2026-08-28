# 连续发言媒体流水线

- 状态：completed
- 日期：2026-08-27
- 关联需求：FR-301、FR-302、FR-303、FR-305、FR-401、NFR-007
- 后续演进：已由 [ADR-0004](../docs/architecture/decisions/0004-session-continuous-avatar-video.md) 的会话级持续视频替代

## 目标

- 一个 utterance 只建立一次 render 全双工流，所有 TTS 分句按序写入同一时间线。
- TTS 生产、渲染和浏览器播放通过有界队列解耦，允许有限预取且保持文本顺序。
- 正常完成等待浏览器播放到最终音频 PTS 后再结束；打断仍立即停播并作废旧代际。

## 非目标

- 不把浏览器媒体从 WebRTC DataChannel 改为 RTP Track。
- 不让 render-svc 持有跨请求恢复的业务会话状态。
- 不在本次变更中提高 TTS 服务的 GPU 并发数或移除回复长度上限。

## 设计边界

- render 内部链路改用全双工 WebSocket；HTTP abort 继续使用独立连接。
- render WebSocket 生命周期与单个 utterance 相同，不跨轮复用。
- `speak.stop(reason=finished)` 携带 `finalPtsUs`，客户端自然排空后发送
  `playback.finished`；`reason=interrupted` 保持立即清理语义。
- 音频是完成判定的主时钟；视频继续按音频 PTS 等待或丢帧追赶。

## 验证

- app：完整 pytest 与 Ruff；覆盖单 utterance 单 render 调用、跨分句连续 PTS、正常排空确认和打断。
- render-svc：完整 pytest 与 Ruff；覆盖 WebSocket PCM 上行、媒体下行、结束和断开清理。
- web：`pnpm typecheck` 与 `pnpm build`。
- 人工待验：真实 CosyVoice/MuseTalk/NVENC、Chrome 连续长回复、段间停顿、首帧、打断和音画同步。

## 完成条件

- 多分句只创建一个 render stream。
- 服务端在客户端确认播放完成前保持 speaking 状态。
- 正常完成不调用前端立即停播路径；打断仍同步停止。
- 协议、代码、测试和长期文档保持一致。

## 结果

- app 将多分句 PCM 固定切为 20ms 帧，经默认 16 帧的有界队列写入单一 render WebSocket。
- render-svc 在一个 utterance 内只创建一次 MuseTalk session 和 NVENC 编码器，并支持输入输出并行。
- 正常完成携带最终音频 PTS；客户端自然排空后回报完成，服务端才提交完整历史并回到 listening。
- 音频 DataChannel 改为可靠有序；视频继续使用 300ms 部分可靠有序传输。
- 验证通过：app 80 项 pytest、render-svc 5 项 pytest、两处 Ruff、前端 typecheck 与 build。
- 未完成实机验证：真实 CosyVoice/MuseTalk/NVENC、Chrome 长回复、首帧、段间停顿、打断和音画同步。

该计划记录 2026-08-27 的阶段性实现；当前权威架构不再按 utterance 重建 render 流。
