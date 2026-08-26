# ASR 服务部署计划

> 状态：completed  
> 最后更新：2026-08-25

## 目标

在开发验证机 `192.168.5.17` 部署可供 `app` 直接调用的私有化流式 ASR 服务，
实现 `shared/schemas/inference-http-protocol.md` 规定的 PCM 记录流、SSE 识别事件和独立
abort 接口。

## 非目标

- 本次不部署或改动 LLM、TTS、render 服务。
- 不复用工作区外的 `funAsr-server` 项目。
- 不提交模型权重、测试录音或真实用户音频。

## 设计边界

- 识别引擎使用固定版本的 FunASR 官方包与官方 2-pass 服务源码构建精简 Runtime；
  本仓库实现协议网关和可复现镜像构建。
- online 结果转换为 `asr.partial`，2-pass offline 结果转换为 `asr.final`。
- 网关按请求维护短生命周期的后端连接，不持有可跨请求恢复的业务会话状态。
- 请求取消、断连或 `/v1/abort` 必须关闭后端 WebSocket 并释放转发任务。
- 快速 VAD 只用于发出控制事件；最终断句和文本以 FunASR Runtime 为准。

## 验证

- PCM 记录任意拆包/粘包、残缺帧和超限帧单元测试。
- FunASR 消息到 SSE 事件的映射、VAD 和 abort 生命周期单元测试。
- Ruff、pytest、容器构建和健康检查。
- 在目标机用 16kHz s16le 中文样本验证 partial/final；记录模型首次下载和实测延迟。

## 风险

- 官方 Runtime 首次启动需下载模型，耗时受 ModelScope 网络影响。
- 开发机是共享机器，资源与延迟数据仅用于 M0/M1，不代表生产容量。
- 能量 VAD 尚未结合浏览器 AEC，数字人播放期间的防回声打断需端到端专项验证。

## 完成条件

- `http://192.168.5.17:19001/health` 可用。
- app 契约测试和真实音频协议测试得到唯一 final 文本。
- 容器具备内存/交换限制、自动重启和持久化模型目录。
- README、架构状态、部署指南和测试边界反映实际部署。

## 部署结果

- 目标机：`192.168.5.17`；外部端口：`19001`；FunASR Runtime 仅开放容器内端口
  `10095`。
- 模型目录：`/home/yj/models/asr`，重建容器不会重复下载权重。
- 网络：镜像构建与 ModelScope 下载使用 `http://192.168.5.5:8890`；容器内服务名、
  localhost 和 `192.168.5.0/24` 通过 `NO_PROXY` 直连。
- 模型：离线 contextual Paraformer、online Paraformer、FSMN VAD 和实时 CT-Transformer
  标点均固定为 `v2.0.4`；FunASR 固定为 `1.4.3`。
- 协议实测：16 kHz mono s16le 样例得到 `vad.start`、连续 `asr.partial` 和唯一
  `asr.final`；实时节奏上传时首个 partial 约 `1.86s`、final 约 `4.77s`。该数据只用于
  连通性验证，不代表真实麦克风或并发容量。
- 中断实测：活动流从 `1` 变为 `0`，`/v1/abort` 返回 `aborted: true`，后端连接已释放。
- 资源快照：Runtime 空闲内存约 `4.16 GiB`，协议网关约 `38 MiB`；ASR 使用 CPU，未占用
  LLM 所需 GPU。
- 本地验证：`uv run pytest -q` 通过 9 项，`uv run ruff check .` 通过。

真实浏览器麦克风、AEC 场景、噪声阈值、并发吞吐和生产延迟仍需在后续端到端阶段验证。
