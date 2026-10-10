# 迭代计划

这里存放迭代计划、待办、调研和临时方案。计划记录未来意图，不是当前系统的权威说明；结论稳定后应同步到 `docs/`，完成后保留状态和结果供追溯。

## 当前材料

- [会话逐轮首输出延迟](session-round-latency.md)：补齐服务端打点、单调计时与逐轮展示，旧记录不回填；验证结果见计划，未发布。

- [系统与审计页下拉框统一](admin-system-selects.md)：已完成默认形象、音色和知识库选择器统一，测试与模拟 API 浏览器验收通过，未发布。
- [管理后台总览刷新修复](admin-overview-refresh.md)：统一 Router 与 Vite 的 `/admin/` 基准路径，保留总览末尾斜杠；按用户要求本轮未验证，未发布。
- [数字人形象页交互优化](admin-avatar-usability.md)：已完成 FlashHead 默认筛选与创建、共用下拉框和完整图片预览，自动化与模拟素材浏览器验收通过，未发布。
- [管理后台侧边栏布局修复](admin-sidebar-layout.md)：移除底部部署说明，修复展开/收起按钮裁切，保留同源托管的 `/admin` 路径。
- [LLM 宿主机端口迁移与显存核验](llm-port-migration.md)：已完成 `18001` 迁移、app 配置同步、共享 GPU 显存预算调整和服务器健康/流式回复验证。
- [技术方案与路线图](technical-roadmap.md)：早期总体方案、选型、里程碑、风险和待确认项；其中目标架构不代表全部已经实现。
- [ASR 服务部署计划](asr-deployment.md)：FunASR Runtime、协议网关、目标机部署与实机验收。
- [TTS 服务部署计划](tts-deployment.md)：CosyVoice 2 协议网关、GPU 容器、音色和实机验收。
- [前端声音控制](frontend-sound-control.md)：已完成的数字人输出音量、静音与恢复方案及验证边界。
- [WebRTC 媒体迁移](webrtc-media-migration.md)：已完成的浏览器媒体 DataChannel 迁移及实机验证边界。
- [连续发言媒体流水线](continuous-utterance-media.md)：已完成的阶段性方案；现由 ADR-0004 的会话级持续视频替代。
- [麦克风降噪与数字人输出防回灌方案](audio-echo-noise-suppression.md)：P2 草案，规划采集能力校验、输出参考检测、ASR 状态门控和扬声器实机验收。
- [app 内部编排职责拆分](app-orchestration-responsibility-split.md)：已完成的内部重构，拆分输入、回复、Render 转发与会话运行时职责，不改变协议和用户行为。
- [数字人形象资源管理闭环](avatar-resource-management.md)：已完成的形象上传、后台预览、启停与软删除；成果已沉淀到 v0.2.1 发布记录。
- [MuseTalk 形象预处理接入](avatar-preprocessing-integration.md)：已完成的异步预处理任务、状态回写与 render-svc 动态加载；FlashHead 后端的对应路径见双渲染后端计划。
- [MuseTalk 与 SoulX-FlashHead 双渲染后端](dual-render-backends.md)：方案 A 已完成仓库实现与自动化验证，等待真实 GPU、长会话和打断延迟验收。
- [音色自动注册与分页](voice-registration-and-pagination.md)：已完成参考文本选填、在线注册、状态回写和音色服务端分页，等待目标 GPU 听感与延迟验收。
- [FlashHead 画面构图扩展到包含身体](flashhead-body-framing.md)：方案 A（关闭人脸裁剪、规范参考图构图、待机循环指纹失效）已实施，等待实机取景验收；竖版分辨率与合成贴回两条路线仍是备选。
- [管理后台服务自测](service-self-test.md)：已完成 ASR/LLM/TTS/render 四项单测页与调试 SSE API，等待目标 GPU 实机验收。
- [渲染自测容量回收](render-self-test-capacity.md)：修复 FlashHead 停止或连续重跑时的回收竞态与建流取消泄漏，验证边界见计划。
- [文档结构优化](documentation-structure-optimization.md)：P2 草案，补齐 `tests/index.md` 的前端 vitest 门禁、治理 `plans/` 状态与分组、同步 `AGENTS.md` 事实性描述、划清两份服务器指南边界。

## 新计划模板

```markdown
# 计划标题

- 状态：draft
- 负责人：待定
- 目标版本：待定
- 关联需求：FR/NFR 编号
- 关联 ADR：无

## 背景与目标
## 非目标
## 设计与任务拆分
## 验证方案
## 风险与回滚
## 完成条件
## 结果与沉淀
```
