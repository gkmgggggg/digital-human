# MuseTalk 形象预处理接入

> 状态：completed  
> 日期：2026-08-28

## 目标

- Admin 上传形象后自动创建异步任务并进入 `processing`。
- render-svc 使用 LiveTalking `genavatar.py` 生成完整 MuseTalk 形象目录。
- 处理完成后资源自动变为 `ready`，失败时记录稳定错误码和原因。
- render-svc 动态发现并按需加载新形象，使 `ready` 资源可用于新会话。

## 边界与风险

- 预处理在 render-svc 所在 GPU 环境执行，不阻塞 app 的请求或实时媒体队列。
- 单个 app worker 串行提交任务，避免多个形象同时抢占 GPU。
- 预处理会与已加载的渲染模型共享 GPU，仍需在目标服务器验证显存峰值和会话中处理时的延迟影响。
- 音色注册器和知识库索引器不在本次范围。

## 验证

- app 测试覆盖成功与失败状态回写。
- render-svc 测试覆盖流式上传和处理接口。
- 两个 Python 服务运行完整测试与 Ruff；Admin 运行测试、类型检查和构建。
- 真实 LiveTalking 运行时、GPU、视频人脸质量和处理耗时需要服务器实测。

## 完成记录

- `services/app`：89 项测试通过，Ruff 通过。
- `services/render-svc`：10 项测试通过，Ruff 通过。
- `web`：全工作区 TypeScript 类型检查通过；Admin 6 项测试和生产构建通过。
- 尚未在目标 GPU 上执行真实素材预处理、显存峰值、处理中实时会话延迟和新形象端到端渲染验收。
