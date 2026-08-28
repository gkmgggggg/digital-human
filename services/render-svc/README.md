# render-svc

原生 MuseTalk 流式渲染与 NVENC H.264 编码服务。服务实现仓库定义的
`WS /v1/render/stream` 和 `POST /v1/abort`，不启动 LiveTalking HTTP/WebRTC 服务；浏览器 WebRTC
由 `services/app` 终结。

当前 M0 部署复用服务器上已经验证过的 MuseTalk Python 运行时、权重和预处理形象：

- 运行时根目录：`/home/yj/projects/LiveTalking`
- MuseTalk 权重：运行时根目录下的 `models/`
- 默认形象：`data/avatars/musetalk_avatar1`
- GPU：物理 GPU 0

服务通过 `DH_RENDER_RUNTIME_ROOT` 动态加载其中的 MuseTalk 推理模块，但只暴露本仓库
协议的 `19004` 端口，不调用 `8010`、WebRTC、LLM、ASR 或 TTS。

`POST /v1/avatars/{avatar_id}/prepare?extension=.mp4` 接收 app 流式提交的形象源素材，调用
运行时中的 `avatars/musetalk/genavatar.py` 生成 MuseTalk v1.5 预处理产物。处理完成的目录会
被动态发现并在新会话首次使用时懒加载，不需要重启 render-svc。WEBM 会先通过 `ffmpeg`
转换为 25fps H.264 MP4。

每个浏览器会话使用一条全双工 render WebSocket。服务以固定帧率持续返回 H.264：静默、
聆听和思考阶段直接读取预处理形象帧，不执行口型推理；收到 TTS PCM 后在同一时间线切换为
MuseTalk 结果，并返回与视频 PTS 对齐的 PCM。MuseTalk session、特征上下文和 NVENC 编码器
在会话内只创建一次；打断只清空当前语音并强制下一帧为 IDR，不关闭连接。

## 开发验证

```bash
uv sync --extra dev
uv run pytest
uv run ruff check .
```

## 服务器启动

```bash
CUDA_VISIBLE_DEVICES=0 \
PYTHONPATH=/home/yj/projects/digital-human/services/render-svc/src \
DH_RENDER_RUNTIME_ROOT=/home/yj/projects/LiveTalking \
DH_RENDER_DEFAULT_AVATAR_ID=musetalk_avatar1 \
DH_RENDER_AVATAR_MAX_MB=500 \
DH_RENDER_AVATAR_PREPARE_TIMEOUT_S=3600 \
/home/yj/projects/LiveTalking/.pixi/envs/default/bin/python -m dh_render.main
```

健康检查：

```bash
curl --fail http://127.0.0.1:19004/health
```

下载依赖或模型时设置：

```bash
export HTTP_PROXY=http://192.168.5.5:8890
export HTTPS_PROXY=http://192.168.5.5:8890
export NO_PROXY=localhost,127.0.0.1,192.168.5.0/24
```
