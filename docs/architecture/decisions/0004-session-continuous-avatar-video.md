# ADR-0004：会话级持续生成数字人视频

- 状态：accepted
- 日期：2026-08-28
- 决策者：项目维护者
- 关联需求：FR-303、FR-305、FR-306、FR-307、FR-401、NFR-004、NFR-007
- 替代：[ADR-0003](0003-continuous-utterance-media.md)

## 背景

按 utterance 建立 render WebSocket 虽然消除了分句间重建，但 listening、thinking 与 speaking
仍属于两套媒体来源。浏览器在本地静默素材和服务端口型视频之间切换时，帧相位、编码状态、
PTS 和视觉细节无法天然连续，状态越频繁，跳变越明显。

OpenAvatarChat 的核心思路不是为每个状态播放独立素材，而是由一个会话级媒体管线持续取帧：
无语音时输出基础形象帧，有语音时输出推理帧，编码器与传输连接不随状态切换重建。

## 决定

app 在 `session.start` 时建立一条会话级 render WebSocket，并维持到 `session.end`。render-svc
以固定 25fps 持续输出 H.264，使用单调递增的会话绝对 PTS：

- 静默、listening 和 thinking 直接按同一相位读取预处理形象帧，不执行 MuseTalk 口型推理；
- speaking 将流式 TTS PCM 输入现有 MuseTalk session，并在相同时间线上输出口型帧和配对 PCM；
- MuseTalk session、形象上下文和 H.264 编码器在整个会话内复用；
- 正常发言结束只返回最终音频 PTS，视频继续生成；
- 打断清空语音、推理结果和在途媒体，确认完成后推进浏览器媒体代际，并强制下一帧为 IDR。

浏览器始终使用同一个 Canvas 和 WebCodecs 解码器。存在已排期语音时以音频为主时钟；没有
语音时以 AudioContext 墙钟推进视频。正常说完不重置视频解码器，只有打断时重建解码器并等待 IDR。

## 后果

- 收益：所有对话状态共享同一视频来源、帧相位、编码上下文和 PTS，显著减少切换跳变。
- 收益：静默阶段绕过口型模型，仅承担基础帧读取、H.264 编码与网络发送成本。
- 成本：每个在线会话会持续占用一个 render session、编码器、带宽和有限 GPU/CPU 资源。
- 成本：render-svc 从纯 utterance 请求处理变为连接内有状态，但连接关闭后无需恢复业务状态。
- 风险：固定帧率生产速度、NVENC 会话上限、持续带宽以及多会话容量仍需真实 GPU 压测。
- 约束：当前 MuseTalk 音频特征以 50Hz 输入配对到 25fps 视频，render fps 固定为 25 的整除值。

## 验证

- render-svc 测试覆盖会话就绪、静默视频、发言边界、音视频下行、流内打断与连接释放。
- app 测试覆盖单会话单 render 连接、跨分句连续 PTS、媒体代际切换和播放排空。
- web 类型检查覆盖新增 `media.start`；浏览器逻辑在打断时重置、正常完成时保留视频时间线。
- 实机验证连续 idle→thinking→speaking→listening、首帧、长回复、主动打断、音画漂移和资源占用。
