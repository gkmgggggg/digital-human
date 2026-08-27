# client — 对话端

## 已实现

| 模块 | 说明 |
|---|---|
| `media/SyncClock.ts` | 音视频同步，音频为主时钟 |
| `media/AudioPlayer.ts` | PCM 精确排期播放 + jitter buffer |
| `media/VideoRenderer.ts` | WebCodecs 硬解 H.264 → Canvas |
| `media/AudioCapture.ts` | AudioWorklet 采集 → 16k PCM |
| `public/mic-worklet.js` | 采集 worklet，运行在音频渲染线程 |
| `hooks/useConversation.ts` | 串联控制 WebSocket、WebRTC DataChannel 与媒体资源 |

## 界面设计

设计语言为**精密仪器 / 控制台**：这套系统本质是信号处理链，
延迟与信号状态是一等公民，界面应当诚实地表达这一点。

| 组件 | 说明 |
|---|---|
| `SignalChain` | ★ 核心。把流水线 ASR→LLM→TTS→RND 暴露为 UI，光流方向即数据流向 |
| `AvatarStage` | 取景器隐喻：四角标记随状态张合，三分线与中心十字，推理态扫描线 |
| `VoiceControl` | 声波环，同心圆随输入电平实时呼吸 |
| `SoundControl` | 输出音量滑杆与静音开关，通过 Web Audio 增益调节且不改变音频排期 |
| `TranscriptBar` | 字幕叠在画面底部；`out` 随音频实际播放进度逐字显示，不提前泄露 LLM 后文 |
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

WebRTC 与 WebCodecs 需现代 Chrome/Edge（WebCodecs 94+）。页面会检测并提示。
