# ADR-0003：按完整发言维持连续渲染与播放时间线

- 状态：superseded
- 日期：2026-08-27
- 决策者：项目维护者
- 关联需求：FR-301、FR-302、FR-303、FR-305、FR-401、NFR-007
- 被替代：[ADR-0004](0004-session-continuous-avatar-video.md)

## 背景

LLM 会把回复切成多个可朗读分句。原实现为每个分句重新建立 render HTTP 流并创建
MuseTalk session 和 NVENC 编码器，导致段间重复启动；媒体生产结束后又通过独立控制通道
立即通知客户端清空播放队列，使正常完成消息可能越过仍在途的媒体。

现有 HTTP 客户端会先完整发送 HTTP/1.1 请求体，再读取响应头，不能为完整 utterance 提供
真正的请求/响应并行。单纯延长原 HTTP 请求会把首帧推迟到全部 TTS 输入发送完成。

## 候选方案

1. 保持每分句一个 render 请求：改动小，但无法消除渲染重建和段间空档。
2. 保持 HTTP 并依赖实现相关的双工行为：协议表面不变，但当前客户端并不支持，首帧风险高。
3. 单 utterance 使用全双工 WebSocket：请求和响应可并行，生命周期清晰，abort 仍走独立 HTTP。
4. 改为浏览器 RTP Track：可使用原生同步，但会改变已接受的浏览器传输决策并引入重编码。

## 决定

采用方案 3。app 与 render-svc 对每个 utterance 建立一个 WebSocket；app 持续发送按序 PCM，
render-svc 同时返回 H.264 媒体记录。LLM 分句和 TTS 请求仍可独立结束，但它们的 PCM 汇入
同一个有界队列和渲染时间线。

浏览器传输继续遵循 ADR-0002。正常生产完成只声明最终音频 PTS，客户端播放到该位置后回报
`playback.finished`，服务端再切回 listening；打断仍立即清空并通过媒体代际隔离迟到数据。

## 后果

- 收益：每轮只创建一次 MuseTalk/NVENC 上下文；TTS 与渲染可流水并行；控制消息不会截断正常尾音。
- 成本：内部 render 协议从 HTTP chunked 迁移为 WebSocket，需要同步客户端、服务端和运维说明。
- 风险：真实 GPU 下仍需测量 TTS 生产速度、render 实时率、WebRTC 积压和最终 PTS 排空行为。
- 约束：render 流不跨 utterance 复用，下游仍不保存需要跨请求恢复的业务状态。

## 验证

- 自动化验证 WebSocket 任意消息拆包、输入结束、取消和资源释放。
- 编排测试验证多个分句只调用一次 render，音频和视频 PTS 连续。
- 浏览器验证正常结束自然排空、打断立即停止、长回复完整输出以及音画漂移。
