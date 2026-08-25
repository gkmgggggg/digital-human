# Linux 服务器当前信息

> 目标主机：`yj@192.168.5.17`（SSH 别名 `mj`）  
> 采集时间：2026-08-25 10:20 CST（2026-08-25 02:20 UTC）  
> 采集方式：SSH 只读命令实测  
> 环境定位：共享的 M0/M1 开发验证机，不作为生产环境

本文记录服务器在采集时刻的硬件、系统、资源和已运行服务。GPU 占用、负载、端口、磁盘余量和容器状态均为动态快照，使用前应重新检查。

## 1. 状态摘要

| 项目 | 当前状态 |
|---|---|
| 主机 | `mj`，Ubuntu 22.04.5 LTS，Linux 5.15.0-190-generic，x86_64 |
| 在线时间 | 5 天 18 小时；负载 `0.07 / 0.29 / 0.45`，整机负载较低 |
| CPU | Intel Core i9-14900KF，24 核 32 线程，最高 6.0 GHz |
| 内存 | 62 GiB；已用 7.4 GiB，可用 54 GiB |
| Swap | 8 GiB；已用约 1 MiB |
| GPU | 2 × NVIDIA GeForce RTX 4090 D，每卡 24,564 MiB；两卡均已有任务 |
| 磁盘 | `/` 可用 43 GiB；`/home/yj` 可用 162 GiB；Docker 分区可用 280 GiB |
| LLM | `Qwen3-14B-AWQ` 已运行，健康检查返回 HTTP 200 |
| 数字人 | LiveTalking 进程已运行，HTTP 入口返回 302 |
| 监控 | Grafana、VictoriaMetrics/Logs/Traces、node/DCGM/nvitop/cAdvisor exporter 正常运行 |
| 外网 | ModelScope 可访问；Hugging Face 本次直连超时 |

与 2026-08-24 的摸底结果相比，服务器已不再是“GPU 全空闲、无代码、无权重”的状态：两张 GPU 已分别承载 LiveTalking 和 vLLM，`~/models` 已占用 9.4 GiB，`~/projects` 已占用 14 GiB。

## 2. 系统与权限

| 项目 | 信息 |
|---|---|
| 操作系统 | Ubuntu 22.04.5 LTS（Jammy） |
| 内核 | 5.15.0-190-generic |
| 架构 | x86_64 |
| 主板/机型 | Micro-Star International，MS-7E06 |
| 登录用户 | `yj`，UID/GID 1005 |
| 用户组 | `yj`、`docker` |
| Docker 权限 | 可不经 `sudo` 执行 Docker |
| sudo | 当前项目约定按无 sudo 权限处理 |

## 3. 硬件与资源

### 3.1 CPU

- Intel Core i9-14900KF，单路 24 核、32 线程。
- 最高频率 6.0 GHz，最低频率 800 MHz。
- 单 NUMA 节点，CPU `0-31` 均位于 NUMA 0。
- 支持 VT-x、AVX2、AVX-VNNI 等指令集。

### 3.2 内存

| 总量 | 已用 | 空闲 | Buff/Cache | 可用 |
|---:|---:|---:|---:|---:|
| 62 GiB | 7.4 GiB | 523 MiB | 54 GiB | 54 GiB |

Linux 会将空闲内存用于缓存，判断容量时应关注“可用”而不是“空闲”。当前 Swap 几乎未使用，但推理容器仍应保持禁用或严格限制 Swap，避免产生延迟抖动。

### 3.3 GPU

| GPU | 型号 | 显存总量 | 已用 | 可用 | 利用率 | 温度 | 当前任务 |
|---:|---|---:|---:|---:|---:|---:|---|
| 0 | RTX 4090 D | 24,564 MiB | 11,034 MiB | 13,043 MiB | 0% | 40°C | LiveTalking Python，约 11,016 MiB |
| 1 | RTX 4090 D | 24,564 MiB | 21,888 MiB | 2,196 MiB | 0% | 43°C | vLLM EngineCore，约 21,878 MiB |

- NVIDIA 驱动版本：595.84。
- 两卡之间为 `PHB` 拓扑，没有 NVLink；不建议为可单卡容纳的模型启用跨卡张量并行。
- 表中的 0% 是采样瞬间的计算利用率，不代表 GPU 未被占用；两张卡均有模型常驻显存。
- GPU 1 仅余约 2.1 GiB，启动新 GPU 服务前必须重新核对显存。

### 3.4 磁盘

| 挂载点 | 文件系统 | 容量 | 已用 | 可用 | 使用率 |
|---|---|---:|---:|---:|---:|
| `/` | ext4 | 98 GiB | 51 GiB | 43 GiB | 55% |
| `/home/yj` | ext4 | 196 GiB | 24 GiB | 162 GiB | 13% |
| `/var/lib/docker` | ext4 | 295 GiB | 58 MiB* | 280 GiB | 1%* |

主要块设备：

- `nvme0n1`：476.9 GiB，承载系统根分区和 Docker LVM 分区。
- `nvme1n1`：1.8 TiB，按用户和监控用途划分 LVM；`/home/yj` 为独立 200 GiB 逻辑卷。
- `sda`：1.8 TiB，当前采集结果未显示挂载点。

\* `df` 显示的是文件系统块使用量；Docker 自身报告镜像逻辑占用 36.35 GB，排查容量时应同时查看 `df` 和 `docker system df`。

## 4. 软件环境

| 组件 | 版本/状态 |
|---|---|
| Docker Engine | 29.7.2 |
| Docker Compose | v5.5.0 |
| NVIDIA Container Toolkit | 1.20.0-1 |
| Python | 3.10.12（系统） |
| uv | 0.12.5，位于用户目录 |
| pixi | 0.77.0，位于 `~/.pixi/bin` |
| Git | 2.34.1 |
| Ollama | 0.32.14，服务为 active，仅监听 `127.0.0.1:11434` |
| ffmpeg | 宿主机命令不可用；需要在容器或项目环境内使用 |

系统服务检查结果：Docker、Ollama、`nvidia-persistenced` 均为 active，未发现失败的 systemd 单元。

## 5. 当前运行的项目服务

### 5.1 vLLM

| 项目 | 当前值 |
|---|---|
| 容器名 | `dh-llm-svc` |
| 镜像 | `vllm/vllm-openai:latest` |
| 模型 | `Qwen3-14B-AWQ` |
| GPU | GPU 1 |
| 模型挂载 | `/home/yj/models/llm/Qwen3-14B-AWQ` → `/model` |
| 端口 | 宿主机 `18000` → 容器 `8000` |
| 重启策略 | `unless-stopped` |
| 健康检查 | `GET http://127.0.0.1:18000/health` 返回 HTTP 200 |
| 模型接口 | `/v1/models` 返回 `Qwen3-14B-AWQ` |

关键启动参数：

```text
--served-model-name Qwen3-14B-AWQ
--enable-prefix-caching
--gpu-memory-utilization 0.85
--max-model-len 8192
--host 0.0.0.0
--port 8000
```

采集时容器已运行约 16 分钟，GPU 1 显存占用约 21.9 GiB。

### 5.2 LiveTalking

| 项目 | 当前值 |
|---|---|
| 项目目录 | `/home/yj/projects/LiveTalking` |
| 启动命令 | `.pixi/envs/default/bin/python app.py` |
| 进程用户 | `yj` |
| 监听地址 | `0.0.0.0:8010` |
| HTTP 检查 | `GET http://127.0.0.1:8010/` 返回 302 |
| GPU | GPU 0 |
| 进程显存 | 约 11.0 GiB |
| 项目占用 | 约 14 GiB，其中 pixi 环境 8.7 GiB、模型 4.6 GiB |

LiveTalking 工作区存在未提交修改和新增文件，维护或更新前不得执行覆盖、重置或全量清理操作。

### 5.3 模型与项目目录

| 路径 | 占用/状态 |
|---|---|
| `~/models/llm/Qwen3-14B-AWQ` | 9.4 GiB，已供 vLLM 使用 |
| `~/models/{asr,embedding,render,rerank,tts}` | 目录已创建，采集时为空 |
| `~/projects/LiveTalking` | 14 GiB，正在运行 |
| `~/projects/digital-human` | 空目录，尚不是 Git 工作区 |
| `~/assets/{avatars,voices}` | 目录已创建，基本为空 |
| `~/data/{logs,minio,qdrant,recordings}` | 目录已创建，基本为空 |

## 6. Docker 与监控

Docker 当前有 13 个镜像、15 个容器，其中 14 个容器正在运行。镜像逻辑占用 36.35 GB；主要镜像为 vLLM（30.8 GB）和 DCGM exporter（2.93 GB）。

正在运行的监控组件包括：

- Grafana：`0.0.0.0:4000`。
- VictoriaMetrics、VictoriaLogs、VictoriaTraces。
- node-exporter、DCGM exporter、nvitop exporter、cAdvisor、smartctl exporter。
- vmauth：`0.0.0.0:4001`。
- smartctl exporter：`0.0.0.0:9633`。

这些组件可直接承载主机、容器、GPU 和链路追踪指标；接入项目前应先确认现有监控栈的租户、标签和数据保留约定。

## 7. 网络与端口

| 项目 | 当前值 |
|---|---|
| 内网地址 | `192.168.5.17/24` |
| 默认网关 | `192.168.5.1` |
| 主网卡 | `enp7s0` |
| Docker 网段 | `172.17.0.0/16`、`172.18.0.0/16`、`172.19.0.0/16` |

采集时的 TCP 监听端口：

| 端口 | 监听范围 | 用途 |
|---:|---|---|
| 22 | `0.0.0.0` / `::` | SSH |
| 4000 | `0.0.0.0` / `::` | Grafana |
| 4001 | `0.0.0.0` / `::` | vmauth |
| 8010 | `0.0.0.0` | LiveTalking |
| 9633 | `0.0.0.0` / `::` | smartctl exporter |
| 11434 | `127.0.0.1` | Ollama |
| 18000 | `0.0.0.0` / `::` | vLLM OpenAI-compatible API |

规划中的 `18080`、`18081`、`19001`～`19004`、`16333`、`19000`、`17880` 目前未监听。`8010` 和 `18000` 已绑定所有网卡，正式联调前应确认内网访问控制、鉴权或反向代理策略。

## 8. 外网与模型下载

- `https://modelscope.cn`：HTTP 200，约 0.22 秒。
- `https://huggingface.co`：本次直连约 4.2 秒后超时。

当前结果说明 ModelScope 可用，但不能仅据一次超时判定 Hugging Face 长期不可达。下载模型前应检查当前 shell 的代理变量，并优先使用 ModelScope 获取中文模型。

## 9. 使用前快速复核

```bash
# 从开发机登录
ssh mj

# 动态资源
uptime
free -h
df -h / /home/yj /var/lib/docker
nvidia-smi

# 服务、容器和端口
docker ps
docker system df
ss -lntup

# 接口健康状态
curl -fsS http://127.0.0.1:18000/health
curl -I http://127.0.0.1:8010/
```

启动新的 GPU 推理服务前，至少确认目标 GPU 的剩余显存、现有进程归属和团队可用时间窗口。该服务器为共享验证机，采集时的空闲算力不等于可长期独占。
