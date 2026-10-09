# 本地服务器部署方案

> 状态：环境相关指南，执行前必须重新核验服务器资源  
> 最后复核：2026-09-02

> 目标机器：`mj` @ `192.168.5.17` ｜ 状态：**开发验证环境（非生产）**

日常状态检查、停止、启动和重启操作见
[本地服务器服务检查与启停手册](local-server-service-operations.md)。

## 1. 机器现状

| 项 | 规格 | 对本项目的意义 |
|---|---|---|
| CPU | i9-14900KF · 24C/32T · 6.0GHz | 充足。P-core 适合 SFU/编码，E-core 跑 IO 服务 |
| 内存 | 62 GiB（可用 ~59） | 够用但不宽裕，见 §3 内存预算 |
| Swap | 8 GiB | **推理服务必须禁止 swap**，触发即延迟崩坏 |
| GPU | **2 × RTX 4090 D · 24 GiB/卡 · 合计 48 GiB** ｜ 驱动 595.84 / CUDA 13.2 | ✅ 满足方案 A，见 §5 |
| 磁盘 | NVMe + LVM + ext4：根 98G / Docker 专用分区 295G / `/home/yj` 独立 196G | ✅ Docker 分区独立，镜像不挤占家目录 |
| 系统 | Ubuntu 22.04.5 · Kernel 5.15 ｜ 已装 Docker / Ollama / NVIDIA 服务 | OK，无失败 systemd 服务，负载低 |
| 网络 | 192.168.5.17 ｜ 网关 192.168.5.1 ｜ 代理 192.168.5.5:8890 | 内网可达，下载需走代理 |
| 监控 | Grafana + VictoriaMetrics / Logs / **Traces** | ✅ 直接复用；**Traces 正好承接延迟打点**，无需自建 |

### ⚠️ 最重要的约束：这是共享服务器

使用说明明确写了「结束使用时关闭自己的进程，不影响他人」「长时间使用需群里协调」。这意味着：

- **不能常驻占满显存**。而实时数字人恰恰需要 LLM/TTS/渲染模型**常驻显存**才能达到延迟目标 —— 这两件事直接冲突。
- **不能作为生产环境**。他人的任务随时可能抢占 GPU，导致延迟指标不可控、演示时翻车。
- **结论**：这台机器定位为 **M0/M1 开发验证机**。M2 之后必须申请独占机器或独立部署节点。
- 检查时负载低、无失败 systemd 服务 —— 当前时间窗口适合立即开工，但**不代表可长期独占**，需与团队协调。

## 2. GPU 实测规格与关键特性

```
GPU 0/1：NVIDIA GeForce RTX 4090 D · 24 GiB 各一 · 合计 48 GiB
驱动 595.84 · 支持至 CUDA 13.2
```

### 4090D 的两个必须知道的特性

**① 算力被削减，但显存带宽未变。**
4090D 是中国特供版，CUDA 核心数与 AI 算力较标准 4090 有削减，**但显存带宽（~1TB/s）基本一致**。这对本项目的影响是不对称的：

| 负载类型 | 瓶颈 | 4090D 影响 |
|---|---|---|
| LLM **decode**（逐 token 生成） | 显存带宽 | ✅ 几乎无影响 |
| LLM **prefill**（首 token 前的上下文编码） | 算力 | ⚠️ 有影响 → 直接影响 TTFT |
| 渲染（MuseTalk 卷积推理） | 算力 | ⚠️ 有影响 → 影响帧率 |
| TTS / ASR | 混合 | 轻微 |

**应对**：把上下文压到最短（历史 6~8 轮 + 摘要），并**务必开启 vLLM Prefix Caching** —— 人设 prompt 命中缓存后 prefill 几乎归零，可以把 4090D 的算力短板绕过去。这是本机 TTFT 达标的关键手段，不是可选优化。

**② 4090 不支持 NVLink，跨卡走 PCIe。**
两卡之间没有高速互联，**张量并行（TP=2）效率很差**，通信开销会吃掉收益。

**结论：不要用 TP=2 跨卡跑 LLM。** 单卡放得下就单卡放，让两张卡跑不同服务。Qwen3-14B-AWQ 约 10 GB，单卡绰绰有余。

## 3. 内存预算（62 GiB）

| 用途 | 占用 |
|---|---|
| 系统 + Docker daemon | ~4 GB |
| ASR（FunASR ONNX Runtime + 网关） | ~4 GB |
| LLM 主机侧（vLLM 加载/换页缓冲） | ~8 GB |
| TTS（CosyVoice2） | ~4 GB |
| 渲染（形象素材帧缓存，**按形象数线性增长**） | ~6 GB/形象 |
| Qdrant（向量库常驻内存） | ~2 GB |
| SFU + 编码缓冲 | ~3 GB |
| **小计（单形象）** | **~31 GB** |

剩余约 28 GB 作为缓冲。**风险**：多形象并存时渲染帧缓存会快速吃满，需限制同时加载的形象数 ≤ 3。

**必做**：给所有推理容器设 `mem_limit` 并关闭 swap 参与（`--memory-swappiness=0`），避免某个服务把整机拖进 swap。

## 4. 磁盘规划

| 内容 | 预估 |
|---|---|
| Qwen3-14B AWQ 权重 | ~10 GB |
| FunASR 模型 | ~2 GB |
| CosyVoice2 模型 | ~5 GB |
| MuseTalk + 依赖（SD-VAE、whisper 等） | ~8 GB |
| BGE-M3 + reranker | ~3 GB |
| 形象素材包（原始视频 + 预处理产物） | ~5 GB/形象 |
| 代码 + 日志 + 测试录音 | ~10 GB |
| **小计** | **~50 GB**（3 个形象）→ 占 196G 的 26% |

`/home/yj` 有 196G，**空间充裕**。注意事项：
- **模型权重统一放 `~/models/`，多项目共享**，避免重复下载（`project/` 下 museTalk / CosyVoice / funAsr-server / VoxCPM 可能已有，先查再下）
- Docker 有独立 295G 分区，镜像不挤占家目录，也不会撑爆 98G 根分区 —— 这个分区规划很好，直接用
- 测试录音与视频产物设自动清理（保留 7 天），渲染产物增长很快

## 5. 部署方案（2 × 4090D · 48G）

### 5.1 显存分配（推荐）

```
gpu0 (PCIe 4.0, 24G) — 渲染与语音，带宽敏感型          
├── render-svc  MuseTalk 720p       ~6 G   ← 大量帧数据回传，必须占 PCIe4.0
├── tts-svc     CosyVoice2          ~4 G
└── 余量                            ~14 G  → 可再起 2 个渲染实例（多路并发）

gpu1 (PCIe 3.0, 24G) — 认知与检索，带宽不敏感型
├── llm-svc     Qwen3-14B-AWQ       ~10 G
│               + KV Cache          ~5 G   （gpu_memory_utilization=0.85）
├── rag-svc     BGE-M3 + reranker   ~3 G
└── 余量                            ~6 G   （安全缓冲，勿占满）
```

ASR 当前使用 FunASR 官方 ONNX/C++ CPU Runtime，不占 GPU。i9-14900KF 足以承担首期 ASR
并发，是否迁移到 GPU 以真实首字和 final 延迟基线决定。渲染每帧要把画面从显存回传到
主机再编码推流，PCIe 带宽是实打实的瓶颈，因此独占 gpu0；LLM 权重加载后几乎不走
PCIe，放在 PCIe 3.0 的 gpu1 上没有损失。

### 5.2 并发能力测算

以渲染为主约束（720p@30fps，单路约 6G 显存 + 约 0.4 卡算力）：

| 配置 | 并发路数 | 说明 |
|---|---|---|
| 保守（首期验证） | **2 路** | gpu0 跑 2 个渲染实例，留足余量 |
| 激进（压测目标） | **3~4 路** | 需实测 4090D 削减后的实际帧率能否撑住 |
| 降到 540p | **5~6 路** | 画质换并发，按场景取舍 |

> ⚠️ 这是**推算值**。4090D 的算力削减对 MuseTalk 帧率的实际影响必须实测，这是 M0 的首要验证项。

### 5.3 LLM 选型：本地 vs 在线

本项目定位全私有化，**LLM 默认本地部署**。在线服务的定位如下：

| 维度 | 本地 Qwen3-14B-AWQ | 在线 API |
|---|---|---|
| TTFT P50 | 100~200ms | 200~600ms |
| **TTFT P95** | **~250ms（稳定）** | **800ms~2s（排队波动）** |
| Prefix Cache | ✅ 完全可控 | ❌ 策略不透明 |
| abort 打断 | ✅ 立即释放算力 | ⚠️ 多数仅能断连，算力与费用照计 |
| 复杂推理能力 | 中 | 强 |
| 数据出网 | ❌ 不出网 | ⚠️ **每句话都出网** |
| 边际成本 | 电费 | 按 token 计费 |

**决策**：
1. **默认本地**。延迟预算给 LLM 仅 250ms，在线服务的 P99 抖动会直接击穿整条流水线，且不可排查、不可优化。
2. **M0 允许在线临时顶替**。先用在线 API 把编排层与打断逻辑跑通，同时并行部署本地 vLLM，可省 1~2 周。
3. **在线作为可选"升级通道"**（P3）。意图分类判定为复杂问题时路由到在线大模型，延迟放宽至 2s，**默认关闭**，且必须客户书面同意数据出网。

**为什么 14B 够用**：本场景回复限 120 字、口语化、强 RAG 约束、库外拒答 —— 模型主要负责组织语言而非推理。在线旗舰模型的优势（多跳推理、长文档）在语音对话中极少触发。

### 5.4 已装 Ollama 的用途

机器上已有 Ollama。定位区分清楚，别混用：

| 工具 | 用途 |
|---|---|
| **Ollama** | 快速验证、模型试玩、离线批处理。量化较重，**不用于生产链路** |
| **vLLM** | 实时对话生产链路。Continuous Batching + Prefix Caching + abort，这三项 Ollama 都不具备或不完善 |

## 6. 环境隔离（遵循服务器规范）

账户**无 sudo**（但在 docker 组），因此 **Docker 不是可选项而是必选项** —— 所有系统级依赖只能在容器内解决。采用 **Docker 优先 + uv 兜底**：

| 服务 | 方式 | 理由 |
|---|---|---|
| llm-svc | Docker（vllm 官方镜像） | 系统依赖重，官方镜像最省事 |
| render-svc | Docker | CUDA/ffmpeg/opencv 系统依赖多 |
| asr-svc / tts-svc | Docker | 同上 |
| orchestrator / gateway | uv 虚拟环境 + tmux/linger | 纯 Python/Go，改动频繁，容器化拖慢迭代。**linger 已开启**，SSH 断开不影响常驻 |
| qdrant / minio / livekit | Docker | 官方镜像直接用 |

**服务自启不用 systemd**：所有容器加 `restart: unless-stopped`，由 root 托管的 docker daemon 负责重启，已实测通过。

代理配置（下载模型与镜像时）：
```bash
export HTTP_PROXY=http://192.168.5.5:8890
export HTTPS_PROXY=http://192.168.5.5:8890
export NO_PROXY=localhost,127.0.0.1,192.168.5.0/24
```

## 7. 端口规划（避开他人占用）

| 端口 | 服务 | 备注 |
|---|---|---|
| 4000 | Grafana | **已被占用**（服务器监控） |
| 18080/TCP | app | HTTP、控制 WebSocket、WebRTC SDP 信令 |
| 临时 UDP 端口 | app WebRTC host candidate | 同网段直连需按 aiortc 实际 candidate 放通；受限环境优先走 TURN |
| 19001 | asr-svc | |
| 19002 | rag-svc | |
| 19003 | tts-svc | |
| 19004 | MuseTalk render | 稳定默认后端 |
| 19005 | FlashHead render | 可选独立实例，真实 GPU 验收前不作为默认 |
| 18001 | llm-svc (vLLM) | 默认宿主机端口；避开其他项目占用的 18000 |
| 16333 | qdrant | |
| 19000 | minio | |

> 统一用 `1xxxx` 段，降低与他人服务冲突概率。部署前先 `ss -tlnp | grep 1[0-9]{4}` 核对。

## 8. 上手步骤

`deploy/scripts/` 下有三个脚本承担日常操作，都要求先设置目标机地址：

```bash
export DH_DEPLOY_HOST=yj@192.168.5.17

deploy/scripts/check-services.sh              # 只读：systemd、容器、健康、渲染后端一致性、GPU
deploy/scripts/deploy.sh                      # 干跑：列出将要同步和删除的内容
deploy/scripts/deploy.sh --apply              # 同步并重启 dh-app
deploy/scripts/deploy.sh --apply --install-units    # 改过 deploy/systemd/*.service 时加上
deploy/scripts/switch-render-backend.sh flashhead   # 成对切换渲染后端
```

`--install-units` 默认关闭，因为同步代码不应顺带改动 systemd 配置。它会先把目标机上现有的
单元备份到 `~/.config/digital-human/unit-backups/<时间戳>/` 再覆盖，然后 `daemon-reload`。
`MemoryMax` 这类 cgroup 属性 `daemon-reload` 即生效于运行中的实例，改内存上限不必重启渲染
服务；只有 `ExecStart` 变更才需要重启，渲染服务对应 `--restart-render`。

`deploy.sh` 默认只干跑，加 `--apply` 才真正执行，且删除清单非空时直接中止。这不是形式：
`--delete` 会删掉目标机上本地没有的文件，服务器仓库目录里曾出现 `.deploy-backups/`
（内含 `dh-admin.sqlite3`、上传素材和 `app.env`），现已加入排除表。

代码和持久化数据必须分开部署。app 的生产环境设置仓库外数据库与素材目录：

```bash
DH_ADMIN_DATABASE_URL=sqlite+aiosqlite:////home/yj/.local/share/digital-human/dh-admin.sqlite3
DH_ADMIN_ASSET_DIR=/home/yj/.local/share/digital-human/admin-assets
```

同步代码时必须使用仓库提供的排除文件，避免覆盖数据库、上传素材、运行时环境或密钥：

```bash
rsync -az --delete --exclude-from=deploy/rsync-excludes.txt \
  ./ yj@192.168.5.17:/home/yj/projects/digital-human/
```

```bash
# 1. 配置免密（本机执行，避免每次输密码）
ssh-copy-id yj@192.168.5.17

# 2. 服务器上确认 GPU
nvidia-smi

# 3. 盘点已有资产（这台机器可能已有模型）
ls -la ~/models/ 2>/dev/null
du -sh ~/* | sort -h

# 4. 确认 Docker + NVIDIA Container Toolkit
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi

# 5. 确认磁盘配额余量
df -h ~ && quota -s 2>/dev/null
```

### 8.1 部署 ASR

ASR 使用官方 FunASR 2-pass CPU Runtime 和本仓库协议网关，模型持久化到
`/home/yj/models/asr`，不占用 GPU：

```bash
cd ~/projects/digital-human/services/asr-svc
mkdir -p /home/yj/models/asr
test -f /home/yj/models/asr/hotwords.txt || \
  printf '# 每行格式：热词 权重\n' > /home/yj/models/asr/hotwords.txt
ASR_PYTHON_IMAGE=zxkj/python:3.11.8-v0.0.1 \
ASR_MODEL_DIR=/home/yj/models/asr \
ASR_HTTP_PROXY=http://192.168.5.5:8890 \
ASR_HTTPS_PROXY=http://192.168.5.5:8890 \
ASR_NO_PROXY=localhost,127.0.0.1,funasr-runtime,asr-svc,192.168.5.0/24,registry.zxkj.com \
docker compose up -d --build
docker compose ps
curl --fail http://127.0.0.1:19001/health
```

compose 不再内置代理默认值，本机的代理地址必须像上面这样显式传入，否则构建和模型下载
会直连外网失败。这些变量对每一次 `docker compose` 调用都要生效，也可写进不入库的
`services/asr-svc/.env`。

首次启动需要下载模型。用以下命令观察进度和诊断失败：

```bash
docker compose logs -f funasr-runtime
docker compose logs --tail=200 asr-svc
```

app 与 ASR 同机运行时配置：

```bash
DH_ASR_ENDPOINT=http://127.0.0.1:19001
```

### 8.2 部署 TTS

TTS 使用 CosyVoice2-0.5B，固定绑定 GPU 0，模型、音色和 ModelScope 缓存均放在宿主机
持久目录：

```bash
cd ~/projects/digital-human/services/tts-svc
mkdir -p /home/yj/models/tts/modelscope-cache /home/yj/config/tts-voices
cp voices.example.json /home/yj/config/tts-voices/voices.json
# 将已获授权、且文本逐字匹配的参考音频放到 default.wav

TTS_PYTORCH_IMAGE=zxkj/python:3.11.8-v0.0.1 \
TTS_HTTP_PROXY=http://192.168.5.5:8890 \
TTS_HTTPS_PROXY=http://192.168.5.5:8890 \
TTS_NO_PROXY=localhost,127.0.0.1,192.168.5.0/24 \
docker compose build tts-svc

TTS_MODEL_DIR=/home/yj/models/tts \
TTS_VOICES_DIR=/home/yj/config/tts-voices \
TTS_CACHE_DIR=/home/yj/models/tts/modelscope-cache \
TTS_GPU_DEVICE_ID=0 \
TTS_HTTP_PROXY=http://192.168.5.5:8890 \
TTS_HTTPS_PROXY=http://192.168.5.5:8890 \
TTS_NO_PROXY=localhost,127.0.0.1,192.168.5.0/24 \
docker compose up -d

curl --fail http://127.0.0.1:19003/health
```

app 与 TTS 同机运行时配置：

```bash
DH_TTS_ENDPOINT=http://127.0.0.1:19003
```

### 8.3 启动与接入 dh-llm-svc

使用 Compose 配置启动 vLLM，并将 app 指向宿主机的 OpenAI 兼容端口。
旧手工容器仍映射 `18000` 时，先按 [llm-svc README](../../services/llm-svc/README.md)
备份并重建，`docker start` 不会应用新的端口。

```bash
cd services/llm-svc
docker compose up -d --no-deps llm-svc
curl --fail http://127.0.0.1:18001/health
```

`services/llm-svc/compose.yaml` 已按历史手工容器的 `docker inspect` 结果落成文件，
默认宿主机端口为 `18001`。共享 GPU 部署前重新核验空闲显存，按需设置
`LLM_GPU_MEMORY_UTILIZATION`；Docker 的 `mem_limit` 限制 RAM，不限制显存。
端口迁移与服务器验收进度见 [迁移计划](../../plans/llm-port-migration.md)。

```bash

DH_LLM_ENDPOINT=http://127.0.0.1:18001/v1
DH_LLM_MODEL=Qwen3-14B-AWQ
DH_LLM_ENABLE_THINKING=false
DH_LLM_REASONING_EFFORT=none
```

实时通话以低延迟和可打断为优先，关闭 Qwen thinking。app 会显式传递
`chat_template_kwargs.enable_thinking=false`，仅消费响应中的 `content`，不再执行
额外的 thinking 标签过滤。

### 8.4 托管 app

将 `deploy/systemd/app.env.example` 复制到
`~/.config/digital-human/app.env`，按实际下游地址调整后，用用户级 systemd 托管：

```bash
mkdir -p ~/.config/digital-human ~/.config/systemd/user
cp deploy/systemd/app.env.example ~/.config/digital-human/app.env
cp deploy/systemd/dh-app.service ~/.config/systemd/user/dh-app.service
systemctl --user daemon-reload
systemctl --user enable --now dh-app.service
curl --fail http://127.0.0.1:18080/health
```

单元文件里设置了 `MemoryMax` 与 `MemorySwapMax=0`。§3 要求所有推理服务禁止参与 swap，
容器侧靠 `mem_limit` 加相等的 `memswap_limit` 实现，systemd 托管的 app 与渲染服务此前
没有任何限制。取值依据实测常驻内存：app 约 0.15 GB（限 6 GB），渲染单形象约 6 GB
（限 20 GB，按 §3 建议的同时加载 ≤ 3 形象留余量）。目标机是 cgroup v2 且已向用户级
管理器委派 `memory` 控制器，用户级单元的这两项才会真正生效——换机器前先确认：

```bash
cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/cgroup.controllers
systemctl --user show dh-app.service -p MemoryMax -p MemorySwapMax
```

`StartLimitIntervalSec=300` 是配合 `RestartSec` 的熔断窗口。systemd 默认窗口只有 10 秒，
渲染服务 `RestartSec=5` 时窗口内最多重启两次，永远触发不到默认的 5 次上限，权重缺失或
CUDA 初始化失败会无限重启下去；放宽到 300 秒后才会在连续失败后进入 `failed`。

### 8.5 部署原生 render-svc

M0 复用服务器上已验证的 MuseTalk Python 环境、权重和预处理形象，但只启动
本仓库的原生 HTTP render 服务，不启动 LiveTalking `8010` 或其内置 WebRTC；浏览器 WebRTC
统一由 app 的 aiortc 网关终结：

```bash
mkdir -p ~/.config/digital-human ~/.config/systemd/user
cp deploy/systemd/render.env.example ~/.config/digital-human/render.env
cp deploy/systemd/dh-render.service ~/.config/systemd/user/dh-render.service
systemctl --user daemon-reload
systemctl --user enable --now dh-render.service
curl --fail http://127.0.0.1:19004/health
```

运行时输入是 24kHz s16le PCM；服务增量降采样到 16kHz 供 MuseTalk 提取音频特征，
视频以 25fps Annex-B H.264 输出，IDR 重复携带 SPS/PPS，使前端 WebCodecs 可从
会话首帧或打断后的恢复帧独立起解。render-svc 在会话内持续输出：静默阶段使用基础形象帧，
说话阶段切换为 MuseTalk 推理帧，并复用同一个 NVENC 编码器。

可选的 SoulX-FlashHead Lite 实例必须使用独立 Python/CUDA 环境和 `19005` 端口，不与
MuseTalk 进程混装依赖：

```bash
cp deploy/systemd/flashhead-render.env.example \
  ~/.config/digital-human/flashhead-render.env
cp deploy/systemd/dh-flashhead-render.service \
  ~/.config/systemd/user/dh-flashhead-render.service
systemctl --user daemon-reload
systemctl --user enable --now dh-flashhead-render.service
curl --fail http://127.0.0.1:19005/health
```

`DH_RENDER_FLASHHEAD_IDLE_SECONDS` 控制待机循环时长（默认 4 秒，0 表示保持静态图）。
循环在形象预处理成功后立即用静音音频推理出来，写入形象目录的 `idle_loop.mp4`。服务启动时会逐个
检查已有形象：缓存存在且指纹匹配就直接读盘复用，只有缺失或失效的才补算，因此常规重启并不会
重新推理。建流路径只读缓存不做推理，待机播放不占 GPU。

补算走的是上传时被跳过（当时有会话在渲染，生成会重置有状态的推理管线，不能打断）或指纹失效
（换了参考图、裁剪开关、seed 或模型类型）两种情况。默认 4 秒配置下实测每段约 2 秒，第一段含
冷启动约 6 秒；启动耗时的大头是模型加载而不是补算。

启动期的补算同时承担 TorchDynamo 首次编译——放到会话线程里首次编译会触发 torch 2.7.1 在
Python 3.10 上的 `fix_vars` 竞态（`InternalTorchDynamoError: local variable 'allnames'`），
待机循环会整段失败并退回静态图。改动这个值或 `DH_RENDER_FPS` 后旧缓存会自动作废重算，
磁盘紧张时可以直接删除 `idle_loop.mp4`。

`DH_RENDER_FLASHHEAD_USE_FACE_CROP` 决定画面取景，默认 `false`。设为 `true` 时上游按人脸框
外扩 2 倍裁剪参考图，输出只有头肩，身体在进入模型之前就被裁掉；人脸靠近画面边缘时裁剪框还会
触边并被非等比拉伸。要输出带身体的画面就保持 `false`，并使用近似 1:1、人物居中、取景到胸口或
腰部以上的参考图：模型对整张 512×512 条件图做生成，条件图里没有身体，输出就不会有身体。改这个
开关或换参考图后，形象目录下的 `idle_loop.json` 指纹不再匹配，待机循环会在下次启动时重新生成。

在 app 环境中用 `DH_FLASHHEAD_RENDER_ENDPOINT=http://127.0.0.1:19005` 配置路由。FlashHead
实例和 MuseTalk 实例可以独立启停；但同卡同时常驻的显存与并发尚未实测，启用前必须检查
GPU 余量。

## 9. 待确认清单

已解决：
- [x] GPU 型号与显存 → 2 × RTX 4090D · 48G
- [x] 磁盘规划 → /home/yj 独立 196G，Docker 独立 295G
- [x] 监控体系 → 复用现有 Grafana + VictoriaTraces

待办：
- [ ] **实测 MuseTalk 在 4090D 上的实际帧率**（M0 首要验证项，决定并发路数）
- [ ] 实测 SoulX-FlashHead Lite 的首帧、显存、25fps、长会话漂移与打断恢复
- [ ] 实测 Qwen3-14B-AWQ + vLLM 开启 Prefix Cache 后的 TTFT
- [ ] 当前 GPU 是否有他人任务、可独占的时间窗口
- [ ] `~/models/` 下已有哪些权重（避免重复下载）
- [ ] `project/` 下 CosyVoice、museTalk、funAsr-server、VoxCPM 是否已在本机跑通 → 直接影响 M0 周期
- [ ] M2 之后的独占机器计划（本机为共享机，见 §1 约束）
