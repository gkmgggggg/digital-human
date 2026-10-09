# render-svc

MuseTalk 与 SoulX-FlashHead Lite 共用的流式渲染协议服务。每个进程通过
`DH_RENDER_BACKEND=musetalk|flashhead` 只加载一种模型，并实现仓库定义的
`WS /v1/render/stream`、`POST /v1/abort` 和管理面的
`GET /v1/avatars/{avatar_id}/preview`（回放形象参考图），不启动 LiveTalking
HTTP/WebRTC 服务；浏览器 WebRTC 由 `services/app` 终结。

当前 M0 部署复用服务器上已经验证过的 MuseTalk Python 运行时、权重和预处理形象：

- 运行时根目录：`/home/yj/projects/LiveTalking`
- MuseTalk 权重：运行时根目录下的 `models/`
- 默认形象：`data/avatars/musetalk_avatar1`
- GPU：物理 GPU 0

FlashHead 实例使用独立 SoulX-FlashHead Python 运行时、CUDA 12.8/PyTorch 2.7.1 环境和
`19005` 端口。官方 Gradio 示例先读取完整音频文件；本适配器不使用其 MP4 分段流程，而是把
24kHz PCM 增量聚合为模型的 24 帧 chunk，维护 8 秒 Wav2Vec 上下文并逐帧送入同一 NVENC
编码时间线。当前适配器因上游 pipeline 在对象上持有 motion state，限制每进程一条活动会话；
扩容使用更多独立进程。

服务通过 `DH_RENDER_RUNTIME_ROOT` 动态加载所选模型运行时。MuseTalk 实例使用 `19004`，
FlashHead 实例使用 `19005`；两者都不承载 WebRTC、LLM、ASR 或 TTS。

MuseTalk 的推理代码不再依赖部署机上的第三方仓库工作树，而是随本仓库分发于
`vendor/livetalking/`（LiveTalking 的部分副本，Apache-2.0，来源与改动见其
`NOTICE.md`）。因此该后端有两个独立的根：

| 配置 | 含义 | 典型值 |
|---|---|---|
| `DH_RENDER_MUSETALK_CODE_ROOT` | 推理代码根，默认指向仓库内 `vendor/livetalking` | 一般不需要设置 |
| `DH_RENDER_RUNTIME_ROOT` | 数据根，存放 `models/` 权重与 `data/avatars` 形象 | `/home/yj/models/render/musetalk` |

上游 `load_all_model()` 按工作目录相对解析权重路径，因此进程的工作目录必须是**数据根**，
而不是 vendored 代码所在目录。FlashHead 仍使用仓库外的独立运行时。

`POST /v1/avatars/{avatar_id}/prepare` 接收 app 流式提交的形象源素材。MuseTalk 调用
vendored 的 `avatars/musetalk/genavatar.py` 生成 v1.5 预处理产物；FlashHead 接受 PNG/JPG 并原子写入参考图
与 manifest。处理完成的目录会被动态发现，不需要重启实例。

每个浏览器会话使用一条全双工 render WebSocket。服务以固定帧率持续返回 H.264：静默、
聆听和思考阶段输出待机帧；收到 TTS PCM 后在同一时间线切换为所选模型结果，并返回与视频
PTS 对齐的 PCM。MuseTalk 的待机帧来自素材视频的镜像循环。FlashHead 的形象只有一张参考图，
待机循环用静音音频推理 `DH_RENDER_FLASHHEAD_IDLE_SECONDS` 秒（默认 4，设为 0 则退回静态图），
落盘为形象目录下的 `idle_loop.mp4` 并按形象缓存在进程内，之后待机镜像循环播放、不再占用 GPU。
循环在形象预处理成功后立即生成；服务启动时逐个检查已有形象，命中缓存就读盘复用，只补算缺失
或指纹失效的那些，常规重启不会重新推理。建流路径只读缓存，绝不现场推理。启动期这一步不只是
为了省掉首个会话的等待：它把 TorchDynamo 的首次编译放在还没有并发推理的阶段完成，会话线程里
首次编译会踩到 torch 2.7.1 + Python 3.10 的 `fix_vars` 竞态。
缓存帧数或分辨率与当前配置不符时会重新生成；生成条件本身变了也会重新生成，判据是与循环同目录的
`idle_loop.json`，记录参考图哈希、`DH_RENDER_FLASHHEAD_USE_FACE_CROP`、seed 与模型类型。
生成失败只记录日志并退回静态图，同一形象最多重试 3 次，不影响会话建立。

`DH_RENDER_FLASHHEAD_USE_FACE_CROP` 决定送进模型的取景。设为 `true` 时上游会按人脸框外扩 2 倍
裁剪，画面只剩头肩；要输出带身体的画面就保持默认的 `false`，并让参考图本身是近似 1:1、人物居中、
取景到胸口或腰部以上的构图——模型是对整张 512×512 条件图做生成，条件图里没有身体，
输出就不会有身体。参考图非正方形时会先按长边等比放大再中心裁剪，竖构图会被裁掉上下。

模型 session、特征上下文和 NVENC 编码器在会话内只创建一次；打断清空当前语音、提升推理 epoch
并强制下一帧为 IDR，不关闭连接。

`DH_RENDER_MAX_CONCURRENCY` 默认 1，待机连接与正在回收的模型 session 同样占用额度；
FlashHead 当前强制为 1。满额时新连接收到 `1013 render capacity exhausted`。
`session.end` 的正常收尾会先关闭模型 session、释放额度，再关闭 WebSocket。app 的渲染
自测闸门覆盖这个回收阶段，等待服务端关闭后才完成自测；主动完成 WebSocket 关闭握手
不能替代资源回收确认。运维排查见
[服务器服务运维指南](../../docs/guides/local-server-service-operations.md#渲染自测提示-render-capacity-exhausted)。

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
DH_RENDER_BACKEND=musetalk \
DH_RENDER_RUNTIME_ROOT=/home/yj/models/render/musetalk \
DH_RENDER_DEFAULT_AVATAR_ID=musetalk_avatar1 \
DH_RENDER_AVATAR_MAX_MB=500 \
DH_RENDER_AVATAR_PREPARE_TIMEOUT_S=3600 \
/home/yj/runtimes/musetalk/.pixi/envs/default/bin/python -m dh_render.main
```

FlashHead 使用 `deploy/systemd/flashhead-render.env.example` 和
`deploy/systemd/dh-flashhead-render.service`。启动前需在其独立环境安装官方依赖和 `av`、
`scipy`，下载 Lite 与 Wav2Vec 权重，并准备至少一个 PNG/JPG 默认形象。真实 GPU 首帧、显存、
持续帧率和打断延迟尚未验收。

健康检查：

```bash
curl --fail http://127.0.0.1:19004/health
curl --fail http://127.0.0.1:19005/health
```

下载依赖或模型时设置：

```bash
export HTTP_PROXY=http://192.168.5.5:8890
export HTTPS_PROXY=http://192.168.5.5:8890
export NO_PROXY=localhost,127.0.0.1,192.168.5.0/24
```
