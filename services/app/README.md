# app — 编排与网关服务

WebSocket gateway + orchestrator + 媒体转发。**全系统唯一有状态服务**；RAG 尚待实现。

完整接口说明见[后端接口参考](../../docs/backend/api-reference.md)；跨端和下游权威契约位于 [`shared/schemas/`](../../shared/schemas/)。

## 已实现

| 模块 | 说明 |
|---|---|
| `media/framing.py` | 二进制分帧 `[1B type][8B pts][4B len][payload]` |
| `media/transport.py` | 传输抽象，保留 WebRTC 升级通道 |
| `media/ws_transport.py` | WebSocket 实现 + 队列驱逐 |
| `media/backpressure.py` | 背压丢帧：只丢非关键帧，音频与 IDR 永不丢 |
| `pipeline/segmenter.py` | LLM 流式分句，首句抢首帧 |
| `pipeline/fsm.py` | 会话状态机 |
| `pipeline/interrupt.py` | 打断控制 + 代际号 + 截断点记录 |
| `pipeline/orchestrator.py` | ASR→LLM→分句→TTS/render 全流式编排 |
| `clients/` | ASR/LLM/TTS/render 异步流客户端 + abort |
| `api/ws.py` | `/ws/control` + `/ws/media/{sid}` |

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
