# LLM 宿主机端口迁移与显存核验

- 状态：completed
- 最后更新：2026-10-09
- 目标：保留其他项目的 `dfs-tts`，将本项目 LLM 默认宿主机端口迁到 `18001`，同步 app 地址并核验显存预算。
- 关联文档：[LLM 部署说明](../services/llm-svc/README.md)、[服务器运维手册](../docs/guides/local-server-service-operations.md)
- 关联 ADR：无

## 背景与边界

2026-10-09 只读检查确认 `mj` 的 `18000` 被 `dfs-tts` 占用；它和停止的
`dh-llm-svc` 都指定 GPU 1。该快照中 GPU 1 总显存 24564 MiB、空闲 19846 MiB。
后续部署必须重新检查，不能把这个快照当作持续可用的资源承诺。

不停止、重建或修改 `dfs-tts` 及公共服务；保持模型、PCM、PTS、流式协议和 GPU 选择不变。
Docker 宿主机端口变更需要重建 LLM 容器，先保留旧容器与运行配置以便回滚。

## 实施与验证

- [x] Compose 增加可配置宿主机端口与 vLLM 显存利用率，默认端口改为 `18001`。
- [x] 同步 Settings、环境变量示例、本地开发配置、运维脚本、部署与 API 文档、验收命令。
- [x] 核查服务器实际镜像、启动参数、app EnvironmentFile、端口与 GPU 占用。
- [x] 备份服务器配置，重建 LLM，降低本实例显存预算以适应共享 GPU。
- [x] `/health`、`/v1/models`、流式短回复、app 配置加载以及 `dfs-tts` 状态核验。
- [x] 运行相关 app pytest、Ruff、Shell 语法、Compose YAML 与服务器 Compose CLI 配置检查。

## 风险与回滚

`--gpu-memory-utilization` 是本 vLLM 实例的模型执行器显存预算比例，不是 Docker 的
GPU 隔离上限。`mem_limit` 限制主机 RAM。共享 GPU 上其他进程增长仍可能导致显存不足，
缩小 KV cache 也可能降低并发容量；需要真实负载与长会话验证。

旧容器保留为停止的备份，恢复时需要先解决其 `18000` 端口冲突；不能通过停止他人服务回滚。
app 环境配置修改前保留备份，LLM 健康后才重启当前运行的 app 使新地址生效。

## 结果与待办

2026-10-09 已完成本地配置、文档同步与 `mj` 服务器部署。服务器上部分源码与文档比本地版本
旧或有差异，这些文件仅修改 LLM 端口，未用本地完整文件覆盖。旧 LLM 容器改名为
`dh-llm-svc-backup-20261009T084458Z` 并保留停止状态，关闭其重启策略。

运行配置和完整容器 inspect 备份在服务器
`/home/yj/.local/state/digital-human/llm-migration-20261009T084458Z/`，目录权限为 `700`；
验收结果保存为其中的 `validation.json`。原镜像 ID 不变，Compose `.env` 按原镜像 digest
固定 vLLM 0.27.1，未拉取其他镜像。

实际部署值为 `18001:8000`、GPU 1、`--gpu-memory-utilization 0.65`；模型与
最大上下文仍为 `Qwen3-14B-AWQ` / `8192`。按 vLLM 启动日志，CUDA 总量为 23.52 GiB，
本实例预算为 15.29 GiB；此前的 0.85 参数对共享 GPU 余量过高。短回复之后实测 LLM
进程使用 15798 MiB（约 15.4 GiB），GPU 1 空闲 4553 MiB（约 4.4 GiB）。
这些是当次快照，不是硬件隔离上限或持续可用资源承诺。

同步了 systemd 的 `~/.config/digital-human/app.env`（localhost 地址）、app 工作目录
`.env`（服务器 IP 地址）和源码默认值；均已用服务器 `Settings` 验证读取 `18001/v1`。
app 的 systemd 服务迁移前后均为 `inactive`，且 `18080` 无监听；没有为了配置生效启动它。
下一次启动 app 会读取新地址。

部署中发现原 Compose 健康检查调用 `python`，但既有镜像仅提供 `python3`。
已改为 `CMD python3 -c ...` 并重建，再次通过全部服务检查。

已完成：`uv run pytest tests/test_clients.py tests/test_admin_debug.py -q`（26 passed）、
`uv run ruff check .`、Settings 默认地址与 `DH_LLM_ENDPOINT` 覆盖检查、
`bash -n`、Compose YAML 解析与端口/内部端口/显存参数检查、`git diff --check`。
本机无 Docker CLI；已在服务器执行 `docker compose config --format json`，核验端口、
内部端口、显存参数、固定镜像与 `python3` 健康检查。

实机通过：Docker `healthy` 且重启次数 0；`/health` 与 `/v1/models` HTTP 200；
流式短回复收到 6 个 SSE 事件和 `[DONE]`，文本为“服务已恢复。”；开发机通过新端口访问
健康接口和模型列表。`dfs-tts` 的容器 ID、启动时间保持不变，仍为 `healthy`。

尚未执行首帧延迟、并发负载、长会话及完整音视频/打断验收；这些不由本次端口迁移和
短回复检查覆盖。缩小显存预算后的高并发容量仍需单独验证。
