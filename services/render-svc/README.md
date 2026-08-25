# render-svc ★GPU瓶颈

## 职责
音驱唇形渲染 + 编码推流。静默态循环 / 说话态无缝切换。

## 接口
见 [`shared/schemas/inference-http-protocol.md`](../../shared/schemas/inference-http-protocol.md)，字段、示例和 app 行为见[后端接口参考](../../docs/backend/api-reference.md)。
app 已实现 PCM 流式上传、带 PTS 的 H.264 分帧消费和取消客户端。

## 依赖
MuseTalk + CUDA + LiveKit

## 启动
```bash
# TODO
```
