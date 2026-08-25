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
| `livetalk/LiveTalkClient.ts` | LiveTalking WebRTC + HTTP 控制适配器 |

## 界面设计

设计语言为**精密仪器 / 控制台**：这套系统本质是信号处理链，
延迟与信号状态是一等公民，界面应当诚实地表达这一点。

| 组件 | 说明 |
|---|---|
| `SignalChain` | ★ 核心。把流水线 ASR→LLM→TTS→RND 暴露为 UI，光流方向即数据流向 |
| `AvatarStage` | 取景器隐喻：四角标记随状态张合，三分线与中心十字，推理态扫描线 |
| `VoiceControl` | 声波环，同心圆随输入电平实时呼吸 |
| `TranscriptBar` | 字幕叠在画面底部（影院/同传隐喻），非聊天气泡 |
| `Telemetry` | 遥测常驻，含漂移条；窄屏自动收为单行 |

**配色语义是严格的**：青绿 = 输入通路（麦克风·识别），琥珀 = 输出通路（推理·合成·发声）。
只有这两个强调色，其余为机身灰阶。

**动效全部为 CSS**，不引入动画库：页面同时在跑 WebCodecs 解码与 rAF 渲染循环，
UI 动画必须让出主线程，且只走 compositor（transform/opacity）。
已适配 `prefers-reduced-motion`。

### ⚠️ Tailwind v4 的一个坑

`index.css` 用的是 `@theme static` 而非 `@theme`。因为本设计大量在内联 `style`
中用 `var(--color-*)` 做动态着色，Tailwind v4 的静态分析看不到这些引用，
默认会把"未使用"的 theme 变量摇掉，导致 `var()` 求值失败并**静默**回退到继承色。

### 开发期调试

`window.__dh` 在 DEV 下暴露了 zustand store，可直接驱动 UI 状态：

```js
__dh.getState().setState('speaking')
__dh.setState({ reply: '测试文本', micLevel: 0.2, connected: true })
```

推理链路尚未接通时，用它验证各状态的视觉表现。

## 开发

```bash
pnpm dev
```

默认代理到本机 `http://127.0.0.1:18080`，可用 `DH_APP_ORIGIN` 覆盖（例如后端运行在其他内网主机上）：

```bash
DH_APP_ORIGIN=http://192.168.5.17:18080 pnpm dev
```

## LiveTalking 模式

前端支持在不移除原有双 WebSocket 链路的前提下切换为
[LiveTalking](https://github.com/lipku/LiveTalking) WebRTC 输出。该模式使用：

- `POST /offer` 建立 WebRTC 会话并接收同步音视频；
- `POST /human` 发送 `chat` 或 `echo` 文本；
- `POST /interrupt_talk` 立即清空服务端待播内容；
- `POST /is_speaking` 更新前端说话状态；
- `GET /sse` 接收与音频播放对齐的回复文本，播报结束后字幕保留约 2 秒；
- `RTCPeerConnection.getStats()` 提供视频解码、丢帧和抖动缓冲遥测。

本地启动 LiveTalking（默认端口示例为 `8010`）后：

```bash
VITE_MEDIA_PROVIDER=livetalk \
LIVETALK_ORIGIN=http://127.0.0.1:8010 \
pnpm dev
```

开发期浏览器请求会走 Vite 的 `/livetalk` 同源代理。生产环境可把
`VITE_LIVETALK_ORIGIN` 设为可访问的 LiveTalking HTTPS 地址，或在网关中提供同名
`/livetalk` 反向代理。完整配置项见 `.env.example`。

LiveTalking WebRTC 连接建立后，前端会自动申请麦克风权限并连接 `/api/asr`。麦克风
以 16 kHz PCM 连续采集，浏览器端能量 VAD 自动切分话轮：连续检测到人声后开始上行，
静音约 600ms 后结束该段，收到最终识别文本后自动调用 `/human`。数字人发声期间检测到
用户说话会先调用 `/interrupt_talk`，再提交新的识别结果。若麦克风或 ASR 不可用，
WebRTC 会话仍保留，可继续使用文字输入。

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

### 局域网 HTTPS

仓库支持通过 `HTTPS_CERT_PATH` 和 `HTTPS_KEY_PATH` 为 Vite 加载本地证书。macOS
开发机可以使用 `mkcert`：

```bash
mkdir -p .cert
mkcert -install
mkcert -cert-file .cert/digital-human.pem \
  -key-file .cert/digital-human-key.pem \
  localhost 127.0.0.1 ::1 192.168.31.204
```

证书目录已被 Git 忽略。局域网其他设备还需要导入 `mkcert -CAROOT` 目录下的
`rootCA.pem`（只分发公开 CA，绝不能分发 `rootCA-key.pem`），并将其设为受信任的根
证书，然后访问 `https://192.168.31.204:5273/`。IP 变化后必须重新签发包含新 IP 的
证书。

生产环境应使用正式域名和受公共 CA 信任的证书，而不是分发开发 CA。

## 浏览器要求

原生模式的 WebCodecs 需 Chrome/Edge 94+，页面会检测并提示；LiveTalking 模式使用
浏览器 WebRTC，不依赖 WebCodecs。
