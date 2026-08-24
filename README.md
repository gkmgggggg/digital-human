# Digital Human · 实时对话数字人系统

全私有化部署的实时数字人对话系统。用户说话 → 数字人在 ~1s 内带口型应答，支持随时打断，全链路数据不出内网。

## 文档

- [产品需求文档（PRD）](docs/05-需求文档.md) — 产品范围、功能需求、验收指标、里程碑与当前差距
- [技术方案计划书](docs/00-技术方案计划书.md) — 架构、选型、延迟预算、里程碑、风险
- [目录结构说明](docs/01-目录结构.md)

## 目录结构

```
digital-human/
├── docs/               方案与设计文档
├── services/           后端服务（每个独立容器）
│   ├── gateway/        信令网关：鉴权、会话路由（Go/Node）
│   ├── orchestrator/   会话编排：状态机、流水线调度、打断控制（Python asyncio）★核心
│   ├── asr-svc/        流式识别（FunASR Paraformer-streaming）
│   ├── llm-svc/        LLM 推理（vLLM + Qwen3）
│   ├── rag-svc/        检索增强（BGE-M3 + reranker + Qdrant）
│   ├── tts-svc/        流式合成（CosyVoice 2）
│   └── render-svc/     音驱唇形渲染 + 推流（MuseTalk）★GPU 瓶颈
├── web/
│   ├── client/         对话客户端（Vue3 + WebRTC）
│   └── admin/          管理后台（形象/音色/知识库/会话）
├── shared/
│   ├── proto/          服务间接口定义
│   └── schemas/        WebSocket 消息协议（前后端共用）
├── assets/
│   ├── avatars/        数字人形象素材包（不入 git，走 MinIO）
│   ├── voices/         音色参考音频（不入 git）
│   └── prompts/        人设与话术模板
├── deploy/
│   ├── docker/         Dockerfile 与 compose
│   ├── k8s/            生产编排
│   └── scripts/        离线部署包构建脚本
├── tests/
│   ├── e2e/            端到端对话回归
│   ├── latency/        延迟打点测量
│   └── eval/           ASR 字准率 / LLM 质量评测集
└── tools/              形象制作、素材预处理等工具脚本
```

## 快速开始（M0 阶段）

```bash
cd deploy/docker && docker compose up -d
```

> 模型权重不入仓库，通过 `deploy/scripts/fetch-models.sh` 从内网 MinIO 拉取。

## 关键约束

- **延迟第一**：任何改动都要跑 `tests/latency`，P95 首帧不得劣化超 10%
- **全流式**：禁止任何环节等待上游"完整输出"
- **打断最高优先级**：barge-in 信号绕过所有队列
