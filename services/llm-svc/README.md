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
