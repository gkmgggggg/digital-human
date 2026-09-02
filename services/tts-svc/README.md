# tts-svc

基于 CosyVoice 2 的流式 TTS 服务，实现 app 所需的
[`/v1/tts/stream`](../../shared/schemas/inference-http-protocol.md)、`/v1/abort`
和管理面的 `GET /v1/voices/{voice_id}/preview`（回放音色参考音频）。
服务输出 24kHz、单声道、s16le 原始 PCM，不封装 WAV 头。

## 服务器要求

- Linux x86_64；
- NVIDIA GPU，建议显存至少 8 GiB；
- NVIDIA 驱动、Docker、Docker Compose v2 和 NVIDIA Container Toolkit；
- 首次构建镜像和下载模型时可访问 GitHub、PyPI/镜像源和 ModelScope。

先在服务器确认 GPU 容器可用：

```bash
nvidia-smi
docker run --rm --gpus all nvidia/cuda:12.1.1-base-ubuntu22.04 nvidia-smi
```

## 准备模型和默认音色

```bash
cd services/tts-svc
mkdir -p runtime-resources/models runtime-resources/voices runtime-resources/cache
cp voices.example.json runtime-resources/voices/voices.json
# 将 3～10 秒、声音清晰、无背景声的单人参考音频放到：
# runtime-resources/voices/default.wav
```

编辑 `runtime-resources/voices/voices.json`。填写 `promptText` 时必须与参考音频逐字一致；留空
则按 cross-lingual 模式注册。参考文本留空更方便，但音色稳定性需结合真实素材试听确认。
参考音频可为 CosyVoice/torchaudio 支持的格式，部署时推荐 16kHz 或更高采样率的单声道 WAV。

构建镜像并下载固定的 CosyVoice 2 模型：

```bash
docker compose build
docker compose run --rm --no-deps tts-svc \
  python -c "from modelscope import snapshot_download; snapshot_download('iic/CosyVoice2-0.5B', local_dir='/models/CosyVoice2-0.5B')"
```

模型和音色目录默认在当前服务目录下，也可以使用服务器持久目录：

```bash
TTS_MODEL_DIR=/home/yj/models/tts \
TTS_VOICES_DIR=/home/yj/config/tts-voices \
TTS_CACHE_DIR=/home/yj/models/tts/modelscope-cache \
docker compose up -d --build
```

## 启动与验证

```bash
docker compose up -d
docker compose logs -f tts-svc
curl http://127.0.0.1:19003/health

curl -fsS http://127.0.0.1:19003/v1/tts/stream \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/octet-stream' \
  -d '{"text":"你好，很高兴见到你。","voiceId":"voice_default","sessionId":"deploy-check","utteranceId":"u1","sampleRate":24000,"format":"s16le"}' \
  --output /tmp/tts-check.pcm

ffplay -f s16le -ar 24000 -ac 1 /tmp/tts-check.pcm
```

app 不在 TTS 同一台服务器时，将 app 的 `DH_TTS_ENDPOINT` 改为
`http://<TTS服务器内网IP>:19003`。只应在受信内网或 VPN 中开放 19003 端口。

停止服务（保留模型和音色）：

```bash
docker compose down
```

## 音色配置

零样本音色：

```json
{
  "voice_default": {
    "mode": "zero_shot",
    "promptText": "希望你以后能够做的比我还好呦。",
    "promptWav": "/voices/default.wav"
  }
}
```

也支持模型内置 SFT speaker：

```json
{
  "voice_default": {"mode": "sft", "speakerId": "中文女"}
}
```

修改音色配置或参考音频后重启容器，启动阶段会重新注册音色特征。

Admin 上传的音色会通过 `POST /v1/voices/{voice_id}/register` 在线注册。TTS 服务将参考音频
与更新后的 `voices.json` 原子写入 `/voices`，因此该目录必须可写并持久化。在线注册与实时合成
共用推理并发闸门，注册期间不会并发修改模型状态。

## 配置

| 环境变量 | 默认值 | 说明 |
|---|---:|---|
| `DH_TTS_MODEL_DIR` | `/models/CosyVoice2-0.5B` | 模型目录 |
| `DH_TTS_VOICES_PATH` | `/voices/voices.json` | 音色配置文件 |
| `DH_TTS_SAMPLE_RATE` | `24000` | 协议输出采样率，须与模型一致 |
| `DH_TTS_MAX_TEXT_CHARS` | `500` | 单次分句最大字符数 |
| `DH_TTS_MAX_CONCURRENCY` | `1` | 同时执行的推理数；提高前需压测 |
| `DH_TTS_QUEUE_SIZE` | `4` | 推理线程到 HTTP 响应的 PCM 缓冲块数 |
| `DH_TTS_VOICE_MAX_MB` | `50` | 在线注册参考音频的最大 MiB |
| `DH_TTS_FP16` | `true` | CUDA 半精度推理 |

Compose 默认绑定 GPU 0，并将内存和 memory+swap 同设为 8 GiB，从而禁止容器使用
swap。支持 `TTS_GPU_DEVICE_ID`、`TTS_MODEL_DIR`、`TTS_VOICES_DIR`、
`TTS_CACHE_DIR`、`TTS_HTTP_PROXY`、`TTS_HTTPS_PROXY` 和 `TTS_NO_PROXY` 覆盖 GPU、宿主机
目录、ModelScope 文本规范化缓存及构建代理。持久化缓存后，已成功启动过的容器重建时无需重新
下载 WeText 资源。

## 开发验证

本地测试不加载模型或要求 GPU：

```bash
uv sync --extra dev
uv run pytest
uv run ruff check .
docker compose config
```

上线前仍需在目标 GPU 上实测首块延迟、实时率、显存、长文本稳定性和打断释放时间。
