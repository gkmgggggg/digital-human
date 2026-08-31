# ADR-0006：渲染模型使用独立进程并由 app 按形象路由

- 状态：accepted
- 日期：2026-08-31
- 决策者：项目维护者
- 关联需求：FR-301—FR-307、FR-501、FR-601、FR-605
- 被替代：无

## 背景

系统当前只有一个 MuseTalk render-svc。产品需要在保留 MuseTalk 稳定路径的同时接入
SoulX-FlashHead Lite。两者的模型运行时和形象产物不同：MuseTalk 当前复用较旧的
PyTorch/CUDA 生态与视频预处理产物；FlashHead 官方运行时使用 PyTorch 2.7.1、CUDA 12.8、
FlashAttention、Wav2Vec 和参考图条件。

浏览器与 app 已经依赖稳定的持续 render 契约：会话级 WebSocket、增量 PCM、连续 H.264/PCM
PTS、流内发言边界、独立 abort，以及打断后 IDR。模型差异不应扩散到这条协议和客户端。

## 候选方案

1. 在同一个 Python 进程加载 MuseTalk 和 FlashHead：路由代码少，但依赖、显存、故障和限流
   相互耦合。
2. 每种模型运行独立 render 实例，由 app 按形象元数据选择 endpoint：增加资源元数据和路由，
   但环境、容量和故障边界清晰。
3. 直接替换 MuseTalk：改动较少，但失去稳定回退和并行验收能力。

## 决定

选择方案 2。

- MuseTalk 和 FlashHead 使用独立 Python 环境、进程、端口、运行时目录和容量限制。
- 两个实例使用相同的 render 协议服务器和 `RenderSession` 行为契约；通过启动配置只选择一个
  backend，单进程不得同时加载两套模型。
- 形象资源保存 `render_backend`。app 在 `session.start` 解析形象时将该值快照到会话，之后
  选择对应的 render client；会话运行期间不跟随管理修改。
- Admin 形象预处理 worker 使用同一元数据选择对应实例的 prepare endpoint。
- 浏览器控制协议、媒体 framing、音频主时钟和 WebCodecs 播放策略保持不变。

## 后果

- 收益：两个模型可以独立安装、升级、限流、重启和回滚。
- 收益：app 和浏览器继续只依赖稳定媒体契约，后续增加其他后端可复用同一路由。
- 成本：资源表和会话记录增加后端元数据，Admin 上传流程增加选择项。
- 成本：部署增加一个端口、环境文件和 systemd 服务。
- 风险：FlashHead 官方流式示例仍以完整音频文件为输入；本项目必须维护真正的增量 PCM
  chunk、推理状态和打断代际隔离。
- 风险：两个实例如果放在同一 GPU，显存和算力仍会竞争；调度必须以实测容量为准。

## 验证

- 自动化验证 MuseTalk 与 FlashHead endpoint 的预处理、会话和 abort 路由。
- render 协议契约测试对两个 backend factory 复用。
- 验证 FlashHead PCM 任意拆包、发言结束补齐、打断丢弃旧 epoch、下一视频帧 IDR。
- 分别检查两个进程的健康状态和过载隔离。
- 在真实 GPU 上测量首帧、持续帧率、显存、长会话漂移和打断响应；未达到门槛时保留
  MuseTalk 默认绑定。

