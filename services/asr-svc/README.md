# asr-svc

## 职责

通过全双工 WebSocket 接收 app 的自描述 PCM 记录流，转发给 FunASR 官方 2-pass Runtime，
并实时输出 VAD、partial 和 final JSON 事件。网关不保存可跨请求恢复的业务会话状态；
断连和 abort 会关闭对应的 FunASR WebSocket。

协议见 [`shared/schemas/inference-http-protocol.md`](../../shared/schemas/inference-http-protocol.md)，
字段、示例和 app 行为见[后端接口参考](../../docs/backend/api-reference.md)。

## 实现

- 识别：FunASR `1.4.3` 与固定官方服务源码提交构建的 CPU Runtime，2-pass 模式；
- online 结果：`asr.partial`；
- offline 纠错结果：`asr.final`；
- VAD：网关快速能量检测负责及时发出控制事件，FunASR FSMN VAD 负责最终断句；
- ITN：FunASR 请求默认开启。

使用单条 WebSocket 是协议要求：HTTP/1.1 客户端通常要等流式请求体结束后才开始交付响应，
无法承载持续麦克风上传期间的实时 partial/final。

选择 CPU Runtime 可把两张 GPU 留给 LLM、TTS 和渲染；服务端把同步推理放入受限线程池，
避免阻塞 WebSocket 事件循环。是否迁移到 GPU 版需以实测首字/最终结果延迟为依据。

## 启动

```bash
cd services/asr-svc
mkdir -p runtime-resources/models
printf '# 每行格式：热词 权重，例如：数字人 20\n' > runtime-resources/models/hotwords.txt
docker compose up -d --build
curl http://127.0.0.1:19001/health
```

首次启动会从 ModelScope 下载模型到 `ASR_MODEL_DIR`。服务器部署建议使用持久目录：

```bash
ASR_MODEL_DIR=/home/yj/models/asr docker compose up -d --build
```

如果目标机无法从 Docker Hub 获取官方 Python 基础镜像，可通过
`ASR_PYTHON_IMAGE` 指定已审核的兼容 Python 3.11 Debian 镜像；网关和 FunASR Runtime
使用相同基础镜像以减少重复下载：

```bash
ASR_PYTHON_IMAGE=zxkj/python:3.11.8-v0.0.1 \
ASR_MODEL_DIR=/home/yj/models/asr \
docker compose up -d --build
```

Compose 默认使用目标环境代理 `http://192.168.5.5:8890` 完成镜像构建和模型下载，
并对 Docker 内部服务与 `192.168.5.0/24` 设置 `NO_PROXY`。如代理地址变化，可覆盖
`ASR_HTTP_PROXY`、`ASR_HTTPS_PROXY` 和 `ASR_NO_PROXY`。

停止服务（保留模型与容器数据）：

```bash
docker compose down
```

## 配置

| 环境变量 | 默认值 | 说明 |
|---|---:|---|
| `DH_ASR_BACKEND_WS_URL` | `ws://funasr-runtime:10095` | FunASR Runtime 地址 |
| `DH_ASR_MAX_RECORD_BYTES` | `1048576` | 单条 PCM 记录上限 |
| `DH_ASR_VAD_FRAME_MS` | `20` | 快速 VAD 帧长 |
| `DH_ASR_VAD_START_FRAMES` | `6` | 连续有声 120ms 后发 `vad.start` |
| `DH_ASR_VAD_END_FRAMES` | `10` | 连续静音 200ms 后发 `vad.end` |
| `DH_ASR_VAD_RMS_THRESHOLD` | `500` | s16le RMS 阈值 |
| `DH_ASR_VAD_PEAK_THRESHOLD` | `1200` | s16le 峰值阈值 |

## 开发验证

```bash
uv sync --extra dev
uv run pytest
uv run ruff check .
docker compose config
```

真实麦克风环境仍需校准 VAD 阈值并验证 AEC、噪声误触发、首字延迟和最终结果延迟。
