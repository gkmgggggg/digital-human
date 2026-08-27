# 项目文档

> 状态：维护中  
> 最后更新：2026-08-25  
> 作用：项目长期知识与规范的总入口

本项目采用文档驱动开发。需求、架构边界、接口契约和验收方式应在实现前明确；代码、测试与文档在同一次变更中保持一致。

## 阅读路径

1. 从[产品需求](product/requirements.md)了解目标、范围和验收指标。
2. 从[系统架构](architecture/index.md)了解运行时链路、模块边界和关键决策。
3. 根据改动范围阅读[前端文档](frontend/index.md)或[后端文档](backend/index.md)。
4. 开发、部署和排障从[指南](guides/index.md)进入。
5. 进行变更前查看[当前计划](../plans/index.md)，完成后按[测试说明](../tests/index.md)验证。

## 信息架构

| 目录 | 内容 | 是否长期权威 |
|---|---|---|
| [`product/`](product/index.md) | 产品目标、需求、用户场景、验收口径 | 是 |
| [`architecture/`](architecture/index.md) | 系统结构、模块边界、跨端契约、ADR | 是 |
| [`frontend/`](frontend/index.md) | 浏览器端结构、媒体播放与 UI 约束 | 是 |
| [`backend/`](backend/index.md) | app 编排服务、推理服务边界与完整接口参考 | 是 |
| [`guides/`](guides/index.md) | 开发、部署、打包、排障操作手册 | 是 |
| [`release-notes/`](release-notes/index.md) | 已发布版本的用户可见变化与迁移提示 | 是 |
| [`../plans/`](../plans/index.md) | 迭代计划、待办、探索和临时方案 | 否，完成后归档或沉淀 |
| [`../tests/`](../tests/index.md) | 测试策略、验证边界、测试资产入口 | 测试基线 |
| [`../shared/schemas/`](../shared/schemas/) | 控制 WebSocket、WebRTC 媒体帧和推理 HTTP 协议 | 可执行契约的权威来源 |

## 文档优先级

发生冲突时按以下顺序处理：

1. `shared/schemas/` 中的现行协议和代码可验证行为；
2. 已接受的[架构决策记录](architecture/decisions/index.md)；
3. 产品需求、架构及前后端长期文档；
4. `plans/` 中的提案和临时记录。

发现代码与长期文档不一致时，不应静默选择一方：在当前变更中修正，或在计划中明确记录差距、负责人和退出条件。

## 维护规则

具体流程、状态标记和完成清单见[文档驱动开发指南](guides/document-driven-development.md)。新增文档应使用稳定、可读的英文小写文件名；标题与正文可使用中文。文档移动后必须更新仓库内引用。
