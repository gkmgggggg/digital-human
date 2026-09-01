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
把启动配置从"只存在于某一次 `docker run`"变成可复现的文件。参数与当时运行中的实例一致，
唯一差异是显式设置了 `memswap_limit`，与 asr-svc、tts-svc 对齐，满足
[本地服务器部署方案](../../docs/guides/local-server-deployment.md) §3 对推理容器禁止参与 swap 的要求。

```bash
cd services/llm-svc
LLM_MODEL_DIR=/home/yj/models/llm/Qwen3-14B-AWQ \
LLM_GPU_DEVICE_ID=1 \
docker compose up -d
curl --fail http://127.0.0.1:18000/health
```

| 变量 | 默认值 | 说明 |
|---|---|---|
| `LLM_IMAGE` | `vllm/vllm-openai:v0.27.1` | 现网容器记录的标签是 `latest`，其内部 `VLLM_IMAGE_TAG` 为 v0.27.1，这里固定到具体版本避免漂移 |
| `LLM_MODEL_DIR` | `/home/yj/models/llm/Qwen3-14B-AWQ` | 只读挂载到容器内 `/model` |
| `LLM_GPU_DEVICE_ID` | `1` | gpu1 承担认知与检索，见部署方案 §5.1 |

⚠️ 已有的 `dh-llm-svc` 容器是手工创建的，Compose 不会接管它。用 Compose 前先
`docker rm -f dh-llm-svc`，否则容器名冲突；替换前确认模型目录与端口映射与上表一致。
