# app — 编排与网关服务

控制 WebSocket + WebRTC gateway、orchestrator 和媒体转发。**全系统唯一有状态服务**；RAG 尚待实现。

完整接口说明见[后端接口参考](../../docs/backend/api-reference.md)；跨端和下游权威契约位于 [`shared/schemas/`](../../shared/schemas/)。

## 已实现

| 模块 | 说明 |
|---|---|
| `media/framing.py` | 二进制分帧 `[1B type][8B pts][4B len][payload]` |
| `media/transport.py` | 浏览器媒体传输抽象 |
| `media/rtc_transport.py` | WebRTC 双 DataChannel、代际隔离和队列驱逐 |
| `media/backpressure.py` | 背压丢帧：只丢非关键帧，音频与 IDR 永不丢 |
| `pipeline/segmenter.py` | LLM 流式分句，首句抢首帧 |
| `pipeline/fsm.py` | 会话状态机 |
| `pipeline/interrupt.py` | 打断控制 + 代际号 + 截断点记录 |
| `pipeline/orchestrator.py` | ASR→LLM→分句→有界 TTS 预取→单 utterance render 流 |
| `clients/` | ASR/render 全双工 WebSocket、LLM/TTS HTTP 流客户端 + abort |
| `api/ws.py` | `/ws/control` + `POST /api/webrtc/offer/{sid}` |

## 待实现

`rag/`、`telemetry.py`。各模型服务需要按
[`shared/schemas/inference-http-protocol.md`](../../shared/schemas/inference-http-protocol.md)
实现推理端；app 侧接入与 mock 测试已经完成。

## 开发

```bash
uv sync --extra dev
uv run pytest
uv run uvicorn dh_app.main:app --reload --port 18080
```

同网段开发可使用 host ICE candidate。跨 NAT 或受限网络通过
`DH_WEBRTC_ICE_SERVERS` 配置 STUN/TURN JSON；生产 TURN 应使用短期凭据。

`DH_RENDER_AUDIO_QUEUE_SIZE` 控制送入单 utterance render 流的 20ms PCM 预取帧数，默认
16（约 320ms）。正常 `speak.stop(finished)` 不清空浏览器媒体；客户端排空到最终 PTS 后确认完成。
