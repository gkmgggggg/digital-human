# 架构文档

架构文档描述长期有效的系统边界和约束，不承担迭代排期。

## 核心文档

- [系统架构规格](system-specification.md)：全链路、服务拆分、媒体传输、接口和开发环境。
- [Admin 控制面架构](admin-control-plane.md)：管理鉴权、资产、会话快照、异步记录与部署边界。
- [仓库结构与职责](repository-layout.md)：当前目录及服务职责。
- [前端架构](../frontend/index.md)：采集、控制、播放和同步约束。
- [后端架构](../backend/index.md)：会话状态、流式编排、下游服务与取消路径。
- [架构决策记录](decisions/index.md)：重要且难以逆转的技术选择。

协议字段与帧格式的最终定义位于 [`shared/schemas/`](../../shared/schemas/)。架构文档解释选择及边界，协议文档定义可互操作的具体契约。
