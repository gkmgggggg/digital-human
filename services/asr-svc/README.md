# asr-svc

## 职责
流式语音识别，输出 partial 与 final 文本。含热词增强与 ITN。

## 接口
见 [`shared/schemas/inference-http-protocol.md`](../../shared/schemas/inference-http-protocol.md)，字段、示例和 app 行为见[后端接口参考](../../docs/backend/api-reference.md)。
app 已实现流式上传、SSE partial/final/VAD 消费和取消客户端。

## 依赖
FunASR Paraformer-streaming / Silero VAD

## 启动
```bash
# TODO
```
