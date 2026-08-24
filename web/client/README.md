# client — 对话端

## 已实现

| 模块 | 说明 |
|---|---|
| `media/SyncClock.ts` | 音视频同步，音频为主时钟 |
| `media/AudioPlayer.ts` | PCM 精确排期播放 + jitter buffer |
| `media/VideoRenderer.ts` | WebCodecs 硬解 H.264 → Canvas |
| `media/AudioCapture.ts` | AudioWorklet 采集 → 16k PCM |
| `public/mic-worklet.js` | 采集 worklet，运行在音频渲染线程 |
| `hooks/useConversation.ts` | 串联全部通道与媒体资源 |

## 开发

```bash
pnpm dev
```

默认代理到 `http://192.168.5.17:18080`，可用 `DH_APP_ORIGIN` 覆盖：

```bash
DH_APP_ORIGIN=http://localhost:18080 pnpm dev
```

## ⚠️ 麦克风需要安全上下文

`getUserMedia` 与 `AudioWorklet` 都要求 HTTPS 或 localhost。
用局域网 IP 访问会直接拿不到麦克风。开发期两种解法：

```bash
# 方案 A：从 localhost 访问（Vite 代理转发到服务器）
pnpm dev   # 然后打开 http://localhost:5273
```

```bash
# 方案 B：Chrome 开发标志
open -a "Google Chrome" --args --unsafely-treat-insecure-origin-as-secure=http://192.168.5.17:5273
```

生产环境必须配 HTTPS。

## 浏览器要求

WebCodecs 需 Chrome/Edge 94+。页面会检测并提示。
