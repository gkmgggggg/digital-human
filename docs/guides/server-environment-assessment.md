# 服务器环境摸底报告

> 状态：历史环境快照，不保证当前仍然有效  
> 最后复核：2026-08-25

> 目标：`mj` @ `192.168.5.17` ｜ 时间：2026-08-24 ｜ 方式：SSH 实测

## 一、结论速览

**整体评价：基础比预期好，可立即开工。** 有一个必须优先处理的兼容性风险（§4.1）。

| 维度 | 状态 |
|---|---|
| GPU 可用性 | ✅ 2×4090D 全空闲，48G 显存，无他人进程 |
| 容器 GPU 直通 | ✅ 实测通过 |
| vLLM | ✅ **镜像已存在**（30.8G，省下大额下载） |
| 监控 | ✅ 全套已运行，含 VictoriaTraces |
| 磁盘 | ✅ 家目录 186G 可用，Docker 分区 280G 可用 |
| 外网 | ✅ 代理可达 HuggingFace 与 ModelScope |
| **CUDA 版本** | ⚠️ **13.0 过新，MuseTalk 生态有兼容风险** |
| 账户权限 | ⚠️ **无 sudo**，但在 docker 组 → 影响可忽略 |
| 基础工具 | ✅ 缺失项均有免 sudo 替代方案 |
| 模型权重 | ❌ 一个都没有，需全量下载 |

## 二、实测数据

### GPU
```
GPU 0: RTX 4090 D · 24564 MiB · 已用 9 MiB · 利用率 0% · 40°C
GPU 1: RTX 4090 D · 24564 MiB · 已用 1 MiB · 利用率 0% · 46°C
计算进程：无
```
**两张卡完全空闲，当前无人使用。** 温度正常，可立即投入实测。

### 存储
| 挂载点 | 容量 | 已用 | 可用 |
|---|---|---|---|
| `/` | 98G | 51G (55%) | 43G |
| `/home/yj` | 196G | 75M (1%) | **186G** |
| `/var/lib/docker` | 295G | 48M (1%) | **280G** |

分区规划很好：镜像与家目录互不挤占，根分区虽已用 55% 但不参与本项目增长。

### 内存
```
总 62G ｜ 已用 2G ｜ buff/cache 38G ｜ 可用 59G ｜ Swap 7G 未用
```

### 软件栈
| 组件 | 版本 | 备注 |
|---|---|---|
| Docker | 29.7.2 | ✅ |
| Docker Compose | v5.5.0 | ✅ |
| nvidia-container-toolkit | 1.20.0-1 | ✅ 直通实测通过 |
| NVIDIA 驱动 | 595.84 | 支持至 CUDA 13.2 |
| **vLLM 镜像** | **0.27.1** | torch 2.13.0+cu130 / **CUDA 13.0** |
| Python (系统) | 3.10.12 | |
| pixi | 已装于 `~/.pixi/bin` | ⚠️ 非交互 shell 未加载 PATH |
| Ollama | 已装，监听 11434 | 无任何模型 |

### 端口现状
已占用：`22` `53` `4000`(Grafana) `4001`(vmauth) `9633`(smartctl) `11434`(Ollama)

✅ **规划的 1xxxx 段全部空闲**，无冲突。

### 监控（可直接复用）
13 个容器在跑：Grafana + VictoriaMetrics/Logs/**Traces** + node-exporter + **dcgm-exporter** + **nvitop-exporter** + cadvisor。

**VictoriaTraces 正好承接计划书的 t0→t6 延迟打点，dcgm-exporter 提供 GPU 指标 —— 可观测性零成本到位。**

### 外网（经代理 192.168.5.5:8890）
```
huggingface.co   200  1.62s
modelscope.cn    302  0.17s
```
**ModelScope 快 10 倍**，中文模型（Qwen/FunASR/CosyVoice）一律走 ModelScope 下载。

## 三、缺失清单

> ⚠️ 账户**无 sudo**，以下均采用免 sudo 方案（详见 §4.3）

| 缺失项 | 用途 | 免 sudo 处理方式 |
|---|---|---|
| **ffmpeg** | 渲染推流必需 | ✅ 容器内自带，无需宿主机安装 |
| g++ / cmake / nvcc | 部分依赖需编译 | ✅ 一律在容器内解决，不碰宿主机 |
| uv | Python 环境隔离 | ✅ `curl -LsSf https://astral.sh/uv/install.sh \| sh`（用户态） |
| pixi PATH | 已装未生效 | ✅ SSH 非交互 shell 不读 `.bashrc`，用绝对路径 `~/.pixi/bin/pixi` |
| `~/models/` | 权重统一存放 | ✅ 直接创建 |
| **全部模型权重** | — | ✅ 需下载约 30G，走 ModelScope，见 §5 |

## 四、风险

### 4.1 ⚠️ 最高优先级：CUDA 13.0 与 MuseTalk 生态的版本鸿沟

现有 vLLM 镜像是 **torch 2.13.0 + CUDA 13.0**，非常新。而 MuseTalk 及其依赖（SD-VAE、whisper、mmcv/mmpose 系列）普遍构建于 **torch 2.0~2.4 + CUDA 11.8/12.1**，其中 mmcv 对 torch 版本有硬绑定，跨版本极易编译失败或运行时崩溃。

**这不是"可能有问题"，而是"大概率有问题"。**

**应对（必须做）**：**每个服务用各自的 CUDA 基础镜像，彻底隔离。**

| 服务 | 基础镜像 | CUDA |
|---|---|---|
| llm-svc | `vllm/vllm-openai:latest`（已有） | 13.0 |
| render-svc | `nvidia/cuda:12.1.x-cudnn8-devel-ubuntu22.04` | **12.1** |
| tts-svc | `nvidia/cuda:12.1.x-*` 或 CosyVoice 官方 | 12.1 |
| asr-svc | FunASR 官方镜像 | 随官方 |

驱动 595.84 向下兼容 CUDA 12.x，**同机跑不同 CUDA 版本的容器完全没问题**。
**绝对不要试图把所有服务塞进同一个环境** —— 这是这类项目最经典的翻车点。

### 4.2 服务器上无任何项目代码与权重

`~/projects` 为空，`~/models` 不存在。你 Mac 上的四个仓库都**不在**服务器上。

### 4.3 ~~sudo 权限未知~~ → 已确认：**无 sudo**，但影响可忽略

```
uid=1005(yj) gid=1005(yj) groups=1005(yj),999(docker)
```

**关键：yj 在 `docker` 组内，可免 sudo 使用 Docker。** 这一条基本抵消了无 sudo 的全部影响 —— 任何系统级依赖都能在容器内解决，而本项目本来就是全容器化设计。

实测确认的能力边界：

| 能力 | 状态 | 说明 |
|---|---|---|
| `docker run/build/compose` | ✅ 免 sudo | 在 docker 组 |
| 容器 `--restart unless-stopped` | ✅ 实测通过 | **服务自启不依赖 systemd**，docker daemon 由 root 托管 |
| `docker pull` 直连 docker.io | ✅ 可达 | 无需配 daemon 代理 |
| `loginctl enable-linger` | ✅ **已自助开启**（Linger=yes） | SSH 断开后用户级进程可常驻 |
| `systemctl --user` | ✅ 可用 | 配合 linger 可托管非容器进程 |
| tmux / screen / nohup | ✅ 均已安装 | 长任务保底方案 |
| 写 `/home/yj`、`/tmp` | ✅ | |
| 写 `/var/lib/docker` | ❌ 只读 | 无影响，走 docker CLI |
| `apt install` | ❌ | 见下方替代方案 |
| 绑定 <1024 端口 | ❌ | 无影响，规划用 1xxxx 段 |

**ffmpeg 的解决**：无需系统安装。
1. **首选**：渲染在容器内进行，镜像自带 ffmpeg（已验证 `vllm/vllm-openai` 内即有 `/usr/bin/ffmpeg`）
2. 宿主机偶尔需要：`docker run --rm -v $PWD:/w -w /w linuxserver/ffmpeg ...`
3. 或下载静态编译版解压到 `~/bin/`，纯用户态

**其余缺失工具**：`uv` 用户态脚本安装；`pixi` 已装于 `~/.pixi/bin`；编译链一律在容器内解决，不碰宿主机。

### 4.4 共享机器约束依然成立

当前空闲不等于可长期独占，M2 之后仍需独占机器（见[本地服务器部署方案](local-server-deployment.md) §1）。

## 五、Mac 本地已有资产（可迁移）

| 仓库 | 体积 | 最近提交 | 价值 |
|---|---|---|---|
| **museTalk** | 4.6G | 「添加 macOS 支持、HeyGem API 服务及中文运行指南」 | ⭐ 已深度改造，含 API 服务封装与运行指南 |
| **CosyVoice** | 11G | 「更新readme文档」 | ⭐ 含大量已生成 wav，说明已跑通 |
| **funAsr-server** | 1.1G | 「添加 Windows 离线部署方案文档和启动脚本」 | ⭐ 已有服务化封装与离线部署方案 |
| VoxCPM | 7.2G | upstream 同步 | 备选 TTS |

**这三个仓库是真实资产，直接改变 M0 的性质**：从"从零部署模型"变成"把已跑通的服务迁移到 Linux + GPU 并串联"。

⚠️ 但注意：museTalk 的改造是 **macOS 向**（MPS 后端），迁到 Linux CUDA 需要回改，不是无痛平移。

## 六、下一步（建议顺序）

1. ~~确认 sudo 权限~~ → 已确认无 sudo，全走容器化（§4.3）
2. **创建目录骨架** → `~/models/`、`~/projects/digital-human/`，安装 uv
3. **代码上服务器** → 优先走内网 git 仓库；无仓库则 rsync（museTalk 4.6G 含权重，建议只传代码，权重重新下）
4. **下载权重（走 ModelScope）** → Qwen3-14B-AWQ / FunASR / CosyVoice2 / BGE-M3，约 30G
5. **🔥 M0 首要验证**：MuseTalk 在 4090D 上的**实际帧率** —— 这决定并发路数，且是全项目最大不确定性
6. **次要验证**：vLLM + Qwen3-14B-AWQ 开启 Prefix Caching 后的 TTFT
7. **接入 VictoriaTraces** 打点，从第一天开始积累延迟数据

## 七、M0 里程碑校准

原计划 M0「技术验证」3 周（从零部署全链路）。基于摸底：

| 有利因素 | 不利因素 |
|---|---|
| vLLM 镜像已就位 | CUDA 13.0 兼容性排查耗时 |
| GPU 全空闲，无需协调 | museTalk 需从 macOS/MPS 回改 CUDA |
| 监控体系现成 | 权重需全量下载 30G |
| 三个仓库已跑通过 | 服务器上零代码零权重 |

**校准结论：M0 维持 3 周，但内部权重重排。**
省下的部署时间应转投到 **MuseTalk 帧率实测 + CUDA 版本隔离验证**上 —— 这两项才是真正的不确定性来源。
