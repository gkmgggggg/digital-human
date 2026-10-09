# llm-svc — vLLM 部署配置

不含自研代码，仅存放 vLLM 官方镜像的启动参数与 compose 片段。

## 关键参数

```bash
--model Qwen3-14B-AWQ
--enable-prefix-caching       # 必开：人设 prompt 常驻，TTFT 可降 40%+
--gpu-memory-utilization 0.85
--max-model-len 8192          # 对话场景够用，越短 TTFT 越低
--served-model-name Qwen3-14B-AWQ
```

**不要用 `--tensor-parallel-size 2`**：4090 无 NVLink，跨卡走 PCIe，TP 通信开销吃掉收益。
14B-AWQ 约 10G，单卡放得下。详见[本地服务器部署方案](../../docs/guides/local-server-deployment.md) §2。

## Compose

`compose.yaml` 由服务器上手工创建的 `dh-llm-svc` 容器反推而来（`docker inspect`，2026-09-01），
把启动配置从"只存在于某一次 `docker run`"变成可复现的文件。模型参数沿用当时实例；
宿主机端口默认改为 `18001`，并允许覆盖端口与显存利用率。显式设置 `memswap_limit`，
与 asr-svc、tts-svc 对齐，满足
[本地服务器部署方案](../../docs/guides/local-server-deployment.md) §3 对推理容器禁止参与 swap 的要求。

```bash
cd services/llm-svc
LLM_MODEL_DIR=/home/yj/models/llm/Qwen3-14B-AWQ \
LLM_GPU_DEVICE_ID=1 \
docker compose up -d
curl --fail http://127.0.0.1:18001/health
```

| 变量 | 默认值 | 说明 |
|---|---|---|
| `LLM_IMAGE` | `vllm/vllm-openai:v0.27.1` | 现网容器记录的标签是 `latest`，其内部 `VLLM_IMAGE_TAG` 为 v0.27.1，这里固定到具体版本避免漂移 |
| `LLM_MODEL_DIR` | `/home/yj/models/llm/Qwen3-14B-AWQ` | 只读挂载到容器内 `/model` |
| `LLM_GPU_DEVICE_ID` | `1` | gpu1 承担认知与检索，见部署方案 §5.1 |
| `LLM_HOST_PORT` | `18001` | 宿主机端口，容器内部仍使用 `8000`；覆盖时同步 app 的 `DH_LLM_ENDPOINT` 和运维检查命令 |
| `LLM_GPU_MEMORY_UTILIZATION` | `0.85` | 本 vLLM 实例按整卡显存比例规划模型执行器预算；共享 GPU 时按实际余量调低 |

可复制本目录的 [`.env.example`](.env.example) 到 `.env` 保存部署值，后续 Compose
重建会继续读取；修改前确认新端口未被监听或由其他容器发布。

app 与 LLM 同机时使用 `DH_LLM_ENDPOINT=http://127.0.0.1:18001/v1`；本地 app
连接 `mj` 时使用 `http://192.168.5.17:18001/v1`。systemd 部署修改
`~/.config/digital-human/app.env`，LLM 健康后重启 `dh-app.service` 使配置生效。

已有的手工容器不会被 Compose 接管；`docker start` 也不会读取新的 Compose 端口或参数。
迁移前检查模型挂载、镜像 ID、启动参数、GPU 与端口，备份配置并保留停止的旧容器：

```bash
backup_name="dh-llm-svc-backup-$(date +%Y%m%d-%H%M%S)"
docker stop dh-llm-svc
docker rename dh-llm-svc "$backup_name"
docker update --restart=no "$backup_name"
docker compose up -d --no-deps llm-svc
```

变更已由 Compose 托管的容器时，用 `docker compose up -d --no-deps llm-svc`
重建；不要仅执行 `docker start` 或 `docker compose restart`。

## 显存预算检查

```bash
docker inspect dh-llm-svc --format '{{json .Config.Cmd}}'
nvidia-smi --query-gpu=index,memory.total,memory.used,memory.free --format=csv
nvidia-smi --query-compute-apps=gpu_uuid,pid,used_gpu_memory --format=csv
```

`--gpu-memory-utilization 0.85` 按整卡显存计算，不是按当前空闲显存计算，也不是 CUDA
或 Docker 强制隔离上限。24564 MiB 的卡对应约 20879 MiB（20.4 GiB）预算；
这是按 `nvidia-smi` 总量的估算，实际预算以 vLLM 启动日志中的 CUDA 可用总量与
`Desired GPU memory utilization` 为准。启动时空闲显存低于实际预算会失败。
应同时为其他服务增长、CUDA 上下文及临时分配留余量。
需要降低预算时，可将 `LLM_GPU_MEMORY_UTILIZATION` 写入此目录的 `.env` 后重建容器，
以保证后续 Compose 操作继续使用相同设置。缩小预算会减少 KV cache 和并发容量，
需要用实际对话负载验证。参数定义见 [vLLM 官方说明](https://docs.vllm.ai/en/v0.27.1/cli/serve/#gpu-memory-utilization)。

Compose 的 `mem_limit: 16g` 与 `memswap_limit: 16g` 限制宿主机 RAM 并禁止容器参与
swap，不限制 GPU 显存。不能仅凭 Docker 的内存限制判断 LLM 能否与其他 GPU 服务共存。

镜像提供 `python3`；容器健康检查使用它访问内部 `8000/health`。若 Docker 的健康日志
出现 `python: not found`，需要用当前 Compose 配置重建，而不是只等待模型加载。

## mj 部署值（2026-10-09）

`mj` 的本目录 `.env` 使用 `LLM_HOST_PORT=18001`、`LLM_GPU_DEVICE_ID=1` 和
`LLM_GPU_MEMORY_UTILIZATION=0.65`，与保留的 `dfs-tts` 共用 GPU 1。镜像按既有
vLLM 0.27.1 的 digest 固定，不在迁移中拉取其他镜像。模型仍为 `Qwen3-14B-AWQ`，
最大上下文仍为 `8192`。仓库通用默认值 `0.85` 不代表该服务器的生效值。

app 的 systemd 环境文件使用 `http://127.0.0.1:18001/v1`；工作目录 `.env` 中的
远程地址使用 `http://192.168.5.17:18001/v1`。验收结果与备份位置见
[迁移记录](../../plans/llm-port-migration.md)。
