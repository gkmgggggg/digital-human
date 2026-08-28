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
| `pipeline/orchestrator.py` | 会话入口、打断、播放确认和组件生命周期协调 |
| `pipeline/input_pipeline.py` | 麦克风 PCM→ASR/VAD 事件流 |
| `pipeline/reply_pipeline.py` | LLM→分句→TTS→会话级持续 render 发言流 |
| `pipeline/render_relay.py` | 持续 render 连接、媒体转发和代际切换 |
| `pipeline/runtime.py` / `state.py` | 会话运行时状态与状态消息推送 |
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

render WebSocket 随浏览器会话建立并持续输出视频；静默、聆听和思考复用同一待机帧序列，
说话时在同一编码时间线上切换为 MuseTalk 结果。正常 `speak.stop(finished)` 不清空浏览器
媒体；客户端排空到最终 PTS 后确认完成。
