# tts-svc

## 职责
流式语音合成，支持零样本音色克隆。首块延迟 ≤ 150ms。

## 接口
见 [`shared/schemas/inference-http-protocol.md`](../../shared/schemas/inference-http-protocol.md)，字段、示例和 app 行为见[后端接口参考](../../docs/backend/api-reference.md)。
app 已实现 PCM chunked 消费和取消客户端。

## 依赖
CosyVoice 2

## 启动
```bash
# TODO
```
