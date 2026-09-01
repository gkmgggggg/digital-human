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

### 转发前的 PCM 规避（FunASR 1.4.3 上游缺陷）

FunASR `1.4.3` 的 `load_bytes()` 会先用 `_is_audio_container()` 嗅探裸 PCM 是否为容器格式。
判定 MP3 的条件是首两字节满足 `FF Ex`，而 s16le 数字静音的采样 `-1` 恰好编码为 `FF FF`，
因此以低电平起始的音频段会被误判成 MP3 并交给 mpg123 解码，结果是这一句抛
`Failed to decode container-formatted audio bytes` 丢失识别结果，或者 mpg123 "resync"
成功后静默返回垃圾波形。在服务器上用真实 FunASR 实测，纯低电平段命中率约 30%，
"静音前导 + 语音"约 2%；健康检查只做 WebSocket 握手，探测不到这条路径。

`sanitize_pcm_for_funasr()` 在转发每个 PCM 记录前把落在该区间的首采样降低 1 LSB
（满量程 32768），使嗅探失效。FunASR 拼接送推理的音频段起点始终是某个完整 WebSocket
消息的起点，因此逐帧处理即可覆盖 online、offline 与 VAD 前导所有拼接情况。

这是针对上游缺陷的规避。升级 FunASR 时应复核 `funasr/utils/load_utils.py` 是否仍有该嗅探，
若上游已修复可移除该函数及其测试。

## 启动

```bash
cd services/asr-svc
mkdir -p runtime-resources/models
printf '# 每行格式：热词 权重，例如：数字人 20\n' > runtime-resources/models/hotwords.txt
docker compose up -d --build
curl http://127.0.0.1:19001/health
```

首次启动会从 ModelScope 下载模型到 `ASR_MODEL_DIR`。服务器部署建议使用持久目录，并把它写进
`services/asr-svc/.env` 而不是每次在命令行传：

```bash
# services/asr-svc/.env（不纳入版本管理，也不会被 rsync 同步覆盖）
ASR_MODEL_DIR=/home/yj/models/asr
```

⚠️ `ASR_MODEL_DIR` 必须对 `docker compose` 的每一次调用都生效。compose 把
`${ASR_MODEL_DIR}/hotwords.txt` 以单文件形式绑定挂载到容器；**一旦某次调用漏了这个变量，
Docker 会在默认路径下把挂载源静默创建成一个空目录**，此后容器里的 `/app/config/hotwords.txt`
是目录而非文件，热词在该容器的整个生命周期内失效，日志只会每次连接打一行
`hotword path is a directory...`。用 `.env` 承载可以避免漏传；排查时用
`docker inspect dh-asr-svc --format '{{range .Mounts}}{{.Source}}{{end}}'` 确认挂载源。

如果目标机无法从 Docker Hub 获取官方 Python 基础镜像，可通过
`ASR_PYTHON_IMAGE` 指定已审核的兼容 Python 3.11 Debian 镜像；网关和 FunASR Runtime
使用相同基础镜像以减少重复下载：

```bash
ASR_PYTHON_IMAGE=zxkj/python:3.11.8-v0.0.1 \
ASR_MODEL_DIR=/home/yj/models/asr \
docker compose up -d --build
```

Compose 不内置代理默认值，`NO_PROXY` 默认只包含 `localhost`、`127.0.0.1` 和两个容器
服务名。需要经代理拉取基础镜像或下载模型的环境，用 `ASR_HTTP_PROXY`、`ASR_HTTPS_PROXY`
和 `ASR_NO_PROXY` 显式传入。这三个变量与 `ASR_MODEL_DIR` 一样，对 `docker compose` 的
每一次调用都要生效，建议一并写进不入库的 `services/asr-svc/.env`：

```bash
ASR_MODEL_DIR=/home/yj/models/asr
ASR_HTTP_PROXY=http://<代理主机>:<端口>
ASR_HTTPS_PROXY=http://<代理主机>:<端口>
ASR_NO_PROXY=localhost,127.0.0.1,funasr-runtime,asr-svc,<内网网段>
```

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
