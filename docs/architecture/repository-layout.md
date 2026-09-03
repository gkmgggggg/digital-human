# 仓库结构与职责边界

> 状态：当前仓库结构说明  
> 最后复核：2026-09-02

## 顶层结构

```text
digital-human/
├── docs/                     长期权威文档
├── plans/                    迭代计划、待办与临时方案
├── tests/                    跨系统测试说明与未来测试资产
├── services/
│   ├── app/                  当前实际后端
│   ├── asr-svc/              FunASR Runtime 协议网关与部署配置
│   ├── llm-svc/              vLLM 启动参数与部署说明
│   ├── tts-svc/              CosyVoice 2 协议网关与 GPU 部署配置
│   └── render-svc/           流式渲染与 NVENC 编码服务，含 MuseTalk 与 FlashHead 双后端
│       └── vendor/           纳入仓库管理的 MuseTalk 推理运行时代码
├── web/
│   ├── client/               React 对话客户端
│   ├── packages/shared/      前端协议类型、传输抽象与共用媒体构件（client 与 admin 共享）
│   └── admin/                React 管理后台，生产由 app 同源托管
├── shared/
│   ├── schemas/              跨端与下游协议权威来源
│   └── proto/                未来 protobuf 资产占位
├── assets/                   提示词与大文件占位目录
├── deploy/
│   ├── systemd/              服务单元与环境示例（app、两个 render 后端）
│   ├── scripts/              部署、健康检查与渲染后端切换脚本
│   ├── runtimes/musetalk/    MuseTalk 运行时环境定义（pixi）与本地改动存档
│   └── docker/ k8s/          占位，当前部署使用 systemd
└── tools/                    项目工具占位
```

根 README 只提供项目概览和入口；具体设计进入 `docs/`，执行中的工作进入 `plans/`，验证口径进入 `tests/`。

## 运行时服务边界

| 服务 | 输入 | 输出 | 状态 | 当前成熟度 |
|---|---|---|---|---|
| `app` | HTTP/WebSocket/WebRTC、Admin HTTP、会话事件、上行 PCM | 控制消息、下行媒体、管理数据、下游请求 | **唯一有状态服务** | 实时链路与 Admin 控制面已实现 |
| `asr-svc` | PCM 流 | VAD、partial/final 文本 | 无状态 | 网关、测试和容器部署已实现 |
| `llm-svc` | prompt | token 流 | 推理缓存不作为业务状态 | 部署说明为主 |
| `tts-svc` | 分句文本 | PCM chunk 流 | 无状态 | 网关、测试和容器部署已实现，待 GPU 实机验收 |
| `render-svc` | PCM chunk | H.264 帧流 | 模型/形象常驻，请求流可取消 | MuseTalk 与 FlashHead 双后端已实现，待更多形象与并发实测 |

会话运行态只能由 `services/app/src/dh_app/session.py` 及编排层持有。Admin SQLite
保存的是配置、会话快照与历史记录，不作为运行中状态机。推理服务必须可取消、可重启，
迟到结果由代际号隔离。

## 文档与契约边界

- `docs/product/` 定义产品范围和验收结果。
- `docs/architecture/` 定义系统边界与技术决策。
- `docs/architecture/admin-control-plane.md` 定义 Admin 与实时链路的隔离、存储和故障边界。
- `docs/frontend/`、`docs/backend/` 定义模块内部约束。
- `shared/schemas/` 定义可以被前后端和下游实现校验的协议字段及 framing。
- 各服务或包的 README 只记录本模块的启动方式、局部实现状态和调试信息，并链接回上述权威文档。

## 大文件

形象视频、模型权重、参考音频、真实用户媒体和生成视频不进入 Git。仓库只保留无敏感性的示例、manifest 或 `.gitkeep`；实际资产由受控对象存储或部署流程提供。

`services/render-svc/vendor/livetalking/` 是例外中的非例外：进入仓库的是推理**运行时代码**，
用于固定版本与可复现部署（见 [ADR-0007](decisions/0007-vendor-musetalk-runtime.md)），其模型
权重仍在仓库之外，由部署流程下载到目标机。该目录下的 `avatars/musetalk/models/` 是模型结构
源码而非权重目录，已在 `.gitignore` 中显式豁免全局 `models/` 规则。
Python 环境定义（`pixi.toml`/`pixi.lock`）另存于 `deploy/runtimes/musetalk/`。
