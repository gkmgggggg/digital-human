# MuseTalk 与 SoulX-FlashHead 双渲染后端计划

> 状态：active  
> 日期：2026-08-31  
> 关联需求：FR-301—FR-307、FR-501、FR-601、FR-605

## 目标

- 保留 MuseTalk 作为稳定渲染后端。
- 新增 SoulX-FlashHead Lite 独立运行实例，使用独立 Python/CUDA 环境和端口。
- 形象资源记录所属渲染后端；新会话按形象快照选择对应 render endpoint。
- 两种后端继续实现相同的 `WS /v1/render/stream`、形象预处理和 abort 契约，app 与浏览器
  媒体协议不感知具体模型。

## 非目标

- 不把 MuseTalk 与 FlashHead 模型加载到同一个 Python 进程。
- 不将官方 Gradio 的完整音频文件、临时 MP4 分段流程接入实时热路径。
- 不在没有真实 4090D/GPU 验证的情况下声明 FlashHead 首帧、并发或打断延迟达标。
- 本次不改变浏览器 H.264 framing、音频主时钟或控制 WebSocket 协议。

## 设计边界

- `services/app` 保存 `render_backend` 资源元数据，通过独立 endpoint 路由形象预处理和会话。
- `services/render-svc` 保持共享协议服务器代码，通过环境变量选择单一后端；同一进程只加载
  MuseTalk 或 FlashHead。
- FlashHead 适配器把 24kHz s16le PCM 增量转换为模型所需 16kHz chunk，输出 RGB 帧后复用
  NVENC Annex-B 编码。
- 打断使用媒体 epoch 隔离旧推理结果；新一代媒体不能收到旧 chunk 的音频或视频。

## 实施步骤

1. 增加 ADR、需求与架构说明。
2. 为资源和会话记录增加 `render_backend`，补 Alembic 迁移。
3. app 增加 render client router，预处理 worker 按后端选择 endpoint。
4. Admin 形象上传增加后端选择并展示后端标签。
5. render-svc 墥加后端工厂、FlashHead 形象准备和实时会话适配器。
6. 增加第二个 systemd 服务与环境示例。
7. 补充自动化测试，并记录未覆盖的 GPU/浏览器验收。

## 验证

- `cd services/app && uv run pytest && uv run ruff check .`
- `cd services/render-svc && uv run pytest && uv run ruff check .`
- `cd web && pnpm typecheck && pnpm build`
- 使用 fake backend 验证两个 endpoint 的会话路由、预处理路由和 abort 路由。
- 使用 fake FlashHead runtime 验证 PCM 任意拆包、chunk 补齐、epoch 隔离、连续 PTS 和 IDR 恢复。
- 真实 4090D 上另行验证模型启动、显存、首帧、25fps、长会话和打断延迟。

## 完成条件

- MuseTalk 现有行为和测试不回退。
- 新上传形象可显式选择 MuseTalk 或 FlashHead，选择结果持久化并用于新会话。
- 两个 render 实例可以独立配置、健康检查、限流、重启和回滚。
- FlashHead 适配层不等待完整发言音频，取消后旧结果不会写回。
- 文档、环境示例、迁移和测试与实际实现一致。

## 当前结果

仓库实现与自动化验证已完成：app 支持按形象后端路由，Admin 支持后端选择，render-svc 可在
两个独立环境中分别启动 MuseTalk 与 FlashHead，FlashHead 适配器实现增量 PCM、epoch 隔离和
NVENC 输出。SQLite 存量升级与全新建库均已验证到 `0002_render_backends`。

计划保持 `active`，直到在目标 4090D 上完成 FlashHead 权重启动、首帧、显存、25fps、长会话
漂移和打断响应验收；这些结果不能由 fake/runtime 单元测试替代。
