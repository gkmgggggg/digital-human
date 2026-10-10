# 真实浏览器全链路验收指南

> 状态：可执行的人工验收流程；服务端逐轮计时已实现；浏览器端到端自动化测量尚待建设<br>
> 适用阶段：M0 出口与 M1 基线<br>
> 最后更新：2026-10-10

## 1. 验收目标

在真实 Chrome/Edge、真实麦克风、真实扬声器或耳机、真实私有化推理服务上验证：

```text
麦克风 → 浏览器 PCM → app → ASR → LLM → TTS → MuseTalk/NVENC
      → app 媒体帧 → 浏览器音频播放/WebCodecs 渲染
```

本指南先建立可重复的人工基线。当前已有事件发生时的服务端单调计时与逐轮首输出延迟，尚无自动化浏览器延迟采集，因此：

- 可以据此判断全链路是否跑通、是否稳定、打断和音画同步是否存在明显问题；
- 使用外部 60fps 录像可以形成 M0 级端到端延迟近似值；
- 会话详情可辅助定位服务端阶段等待，但不能把服务端首输出或人工观察视为精确的浏览器端到端 P95 或生产性能结论。

## 2. 验收出口

### M0 出口

- 单路真实语音完成 ASR→LLM→TTS→render→浏览器播放；
- 端到端视频首帧延迟 P95 ≤ 3.0s；
- render 实际输出不低于 25fps；
- 连续 10 轮无崩溃、无失声、无持续音画漂移；
- 会话结束后 app 活跃会话、TTS/render 活跃流回到 0。

### M1 基线

- 端到端视频首帧延迟 P95 ≤ 2.0s；
- 打断响应延迟 P95 ≤ 500ms；
- 唇音同步误差 P95 ≤ 120ms；
- 连续 10 轮稳定，并能在打断后继续下一轮；
- 控制通道不被媒体拥塞阻塞。

M0 通过不等于 M1 通过。自动打断的 AEC、防回声和概率阈值尚未完整实现时，应记录为已知缺口，不能降低验收口径后宣称通过。

## 3. 固定验收环境

每次报告必须记录：

| 项目 | 示例 |
|---|---|
| 日期与时区 | `2026-08-26 Asia/Shanghai` |
| Git commit | `git rev-parse HEAD` |
| 工作区状态 | `git status --short` |
| 浏览器 | Chrome/Edge 完整版本号 |
| 客户端机器 | Mac 型号、系统版本 |
| 麦克风/输出 | 设备名称；耳机或扬声器 |
| 网络 | 有线/Wi-Fi、客户端与服务器地址 |
| 服务端 | `192.168.5.17`，2×RTX 4090D 共享机 |
| 模型/资源 | ASR Runtime、LLM 模型、voiceId、avatarId |
| GPU 占用背景 | 是否有其他任务、两张卡的基线显存与利用率 |

共享 GPU 上的数据只作为 M0/M1 开发基线。运行过程中若有他人任务抢占 GPU，应作废该组性能样本，但可保留功能缺陷记录。

## 4. 服务端预检

在客户端执行：

```bash
curl --fail http://192.168.5.17:18080/health
curl --fail http://192.168.5.17:19001/health
curl --fail http://192.168.5.17:18001/health
curl --fail http://192.168.5.17:18001/v1/models
curl --fail http://192.168.5.17:19003/health
curl --fail http://192.168.5.17:19004/health
```

最低预期：

- app 返回 `status=ok`；
- ASR 返回 `status=ok` 且 backend 指向 FunASR Runtime；
- vLLM `/v1/models` 包含 `Qwen3-14B-AWQ`；
- TTS 返回 24000Hz 且包含 `voice_default`；
- render 返回 `musetalk-nvenc`、25fps 和可用 avatar。

记录预检前的空闲计数：app `sessions=0`，ASR/TTS/render `activeStreams=0`。健康端点只证明服务进程可响应，不能代替一次真实推理。

在服务器另开终端持续观察：

```bash
watch -n 1 nvidia-smi
```

按实际托管方式查看日志：

```bash
journalctl --user -u dh-app -f
journalctl --user -u dh-render -f
```

ASR/TTS 若由 Compose 托管，则分别在服务目录执行：

```bash
docker compose logs -f --tail=100
```

验收日志不得记录或提交真实用户音频、密钥和未经脱敏的个人信息。

## 5. 启动真实浏览器客户端

在 Mac 本地运行 Vite，通过代理连接服务器 app：

```bash
cd web
pnpm install
DH_APP_ORIGIN=http://192.168.5.17:18080 pnpm dev
```

使用 Chrome/Edge 打开：

```text
http://localhost:5273
```

必须从 `localhost` 访问，才能在不配置正式 HTTPS 的开发环境中使用麦克风和 AudioWorklet。不要直接打开 `http://192.168.5.17:5273`。

浏览器准备：

1. 允许麦克风权限，并确认系统输入设备正确；
2. 首轮优先使用耳机，先隔离回声问题；随后再用扬声器验证 AEC；
3. 打开 DevTools 的 Console 和 Network；
4. 在 Network 中确认 `/ws/control`、`POST /api/webrtc/offer/<sessionId>` 成功，并在 `chrome://webrtc-internals` 确认 PeerConnection connected、`audio`/`video` DataChannel open；
5. 清空旧日志，勾选 Preserve log；
6. 关闭会改变性能的其他标签页、屏幕录制软件和下载任务，测延迟时保持同一浏览器窗口尺寸。

## 6. 固定测试话术

使用同一套短句可减少回答长度差异：

| 编号 | 输入 | 验证重点 |
|---|---|---|
| V1 | “你好，请用一句话介绍你自己。” | 标准语音主链路 |
| V2 | “今天是二零二六年八月二十六日。” | 数字、日期与 ITN |
| V3 | “请重复：数字人、语音识别、口型同步。” | 专有词与字幕 |
| V4 | “请只回答：收到。” | 最短回复与首帧 |
| V5 | “先说一，再说二，最后说三。” | 分句顺序 |
| T1 | 文本输入“请只回答：文本链路正常。” | 绕过 ASR 的下游链路 |

每次说完后保持安静，避免下一轮语音被识别为上一轮尾音。

## 7. 验收用例

### E2E-01 文本链路冒烟

1. 点击开始，确认 UI 进入 `listening`；
2. 输入 T1；
3. 确认状态依次出现 `thinking`、`speaking`、`listening`；
4. 确认 `out` 字幕在声音开始后随实际播放逐字出现，不提前展示未播放后文；同时能听到语音、Canvas 出现说话画面；
5. 确认无 `LLM_TIMEOUT`、`RENDER_BUSY` 或 WebCodecs 错误。

失败定位：文本链路失败时先排除 ASR，依次检查 vLLM、TTS、render 和媒体下行。

### E2E-02 真实语音主链路

1. 说 V1；
2. 确认麦克风电平变化；
3. 确认出现 ASR partial 和 final 字幕；
4. 确认回答、声音和口型画面均出现；
5. 重复 V2～V5；
6. 记录错字、漏字、重复 final、字幕顺序和音画异常。

### E2E-03 连续 10 轮

顺序执行 V1～V5 两遍，中途不刷新页面。每轮记录：

- 是否回到 `listening`；
- 是否仍能收到麦克风和媒体帧；
- decoded/rendered/dropped/queue/drift；
- 是否出现无声、花屏、卡死、重复回复或上一轮串流；
- app、ASR、TTS、render 的 active 数是否随本轮正确升降。

任一轮必须刷新页面或重启服务才能继续，均判定连续稳定性失败。

### E2E-04 手动打断

分别在 `thinking` 和 `speaking` 阶段各执行至少 5 次：

1. 让模型回答一个可能稍长的问题；
2. 点击打断；
3. 确认声音立即停止、Canvas 不再继续播放旧帧、状态回到 `listening`；
4. 确认 `out` 字幕停在实际已播内容，没有补出尚未播放的后文；
5. 立即说 V4，确认新一轮可以正常回答；
6. 检查日志中旧 utterance 没有继续写回或发送媒体。

### E2E-05 自动打断与回声

分两组执行：

- **耳机组**：数字人说话时用户插话，验证 `vad.start` 能触发打断；
- **扬声器组**：用户不说话，让数字人正常播报，观察其自身声音是否误触发；再主动插话。

每组至少 5 次，分别记录成功、漏触发、误触发。当前 AEC 与语音概率阈值尚未完成，失败结果用于建立缺陷基线，不应被省略。

### E2E-06 会话回收

1. 点击停止；
2. 确认麦克风指示关闭、控制 WebSocket 与 PeerConnection/DataChannel 关闭、声音停止；
3. 再次开始并完成 V4；
4. 重复开始/停止 5 次；
5. 最后查询全部 health，确认 `sessions`/`activeStreams` 回到 0；
6. 检查 GPU 显存没有随每次会话持续增长。

## 8. 延迟测量

### 8.1 当前可执行的 M0 近似测量

测量时可同时打开管理后台会话详情，检查每轮首输出分段与累计值。语音累计从 app 收到
VAD 结束起算，包含能量 VAD 确认之后的 ASR 等待，不包含真实最后一个字到 VAD 确认的
延迟；渲染首帧也不包含浏览器传输、排期与显示。两者均不能替代下面的外部录像测量。

用独立手机或相机以至少 60fps 同时录到用户、浏览器画面和扬声器声音。耳机测量无法让外部设备同时可靠录到输出，因此延迟录像使用扬声器，并单独执行回声测试。

每条样本标记：

- `F0`：用户最后一个字的可辨识结束帧；
- `FA`：数字人第一段可听声音帧；
- `FV`：第一张明确说话口型的视频帧；
- `FI`：点击打断或用户插话开始帧；
- `FS`：数字人声音完全停止帧。

按录像帧率换算：

```text
audio_first_ms = (FA - F0) / fps × 1000
video_first_ms = (FV - F0) / fps × 1000
interrupt_ms   = (FS - FI) / fps × 1000
```

建议采集 30 条有效语音样本，排序后报告 P50、P95 和最大值。60fps 的时间分辨率约为 16.7ms，报告中必须注明这是人工近似测量。

### 8.2 当前 UI 遥测的正确解释

Telemetry 中的 decoded/rendered/dropped/queue 用于判断浏览器解码与队列健康；drift 是“视频帧 PTS 相对音频播放时钟”的调度漂移。

drift 不是音素与可见嘴形之间的真实唇音同步误差，因此不能仅凭 drift 宣称 NFR-003 通过。正式唇音同步验收需要带音素标记的固定音频样本和离线视听对齐分析，或经过校准的人工逐帧标注。

### 8.3 建立正式 P95 前必须补的打点

FR-603 至少需要记录以下时间点，并通过 `sessionId + utteranceId` 关联：

| 标记 | 位置 |
|---|---|
| `t_user_eos` | 浏览器端 VAD/固定音频注入结束 |
| `t_asr_final` | app 收到 ASR final |
| `t_llm_first_delta` | app 收到首个 LLM delta |
| `t_tts_first_pcm` | app 收到首个 TTS PCM |
| `t_render_first_frame` | app 收到首个 render 视频帧 |
| `t_audio_scheduled` | 浏览器首块 PCM 实际排期 |
| `t_video_painted` | 浏览器首帧实际绘制 |
| `t_interrupt` / `t_audio_stopped` | 打断产生与客户端停声 |

服务端使用 monotonic clock，浏览器使用 `performance.now()`；跨机器时间点不能直接相减。端到端指标应在浏览器同一时钟域计算，服务内部阶段指标在 app 时钟域计算，再通过关联 ID 汇总。

## 9. 结果记录模板

每次验收先执行 `mkdir -p tests/e2e/reports`，再把以下模板复制到 `tests/e2e/reports/YYYY-MM-DD-<commit>.md`。真实用户音频和录像不提交 Git，只记录受控存储位置或匿名样本编号。

```markdown
# 浏览器全链路验收报告

- 日期：
- Commit：
- 工作区是否干净：
- 浏览器/客户端：
- 麦克风/输出设备：
- 网络：
- GPU 背景负载：
- 模型、voiceId、avatarId：

## 预检

| 服务 | health | 版本/资源 | 结果 |
|---|---|---|---|
| app | | | |
| ASR | | | |
| vLLM | | | |
| TTS | | | |
| render | | | |

## 功能用例

| 用例 | 样本数 | 通过 | 失败 | 证据/问题 |
|---|---:|---:|---:|---|
| E2E-01 文本链路 | 1 | | | |
| E2E-02 语音链路 | 5 | | | |
| E2E-03 连续对话 | 10 | | | |
| E2E-04 手动打断 | 10 | | | |
| E2E-05 自动打断 | 10 | | | |
| E2E-06 会话回收 | 5 | | | |

## 指标

| 指标 | 样本数 | P50 | P95 | Max | 门槛 | 结论 |
|---|---:|---:|---:|---:|---:|---|
| 音频首响 ms | | | | | 记录值 | |
| 视频首帧 ms | | | | | M0 ≤3000 / M1 ≤2000 | |
| 手动打断 ms | | | | | ≤500 | |
| 自动打断 ms | | | | | ≤500 | |
| 调度 drift ms | | | | | 观察项 | |

## 资源与稳定性

- GPU 峰值/结束后显存：
- dropped/queue 峰值：
- 结束后 sessions/activeStreams：
- 错误日志：

## 结论

- M0：通过 / 不通过
- M1：通过 / 不通过 / 未评估
- 未覆盖项：
- 阻塞缺陷：
```

## 10. 失败定位顺序

| 现象 | 首查 |
|---|---|
| 没有 session ID | app `/health`、控制 WS、浏览器 Console |
| 有麦克风电平但无 ASR | 媒体 WS `0x10`、ASR activeStreams、FunASR 日志 |
| 有 ASR final 但无字幕增量 | vLLM `/v1/models`、app LLM 日志 |
| 有字幕但无声音 | TTS activeStreams、voiceId、下行 `0x01` |
| 有声音但无画面 | render 日志、`0x04/0x02`、WebCodecs 错误 |
| 画面持续落后 | dropped/queue/drift、GPU 利用率、网络抖动 |
| 打断后旧内容继续播放 | 客户端 AudioPlayer/VideoRenderer 清理、媒体队列、generation/abort 日志 |
| 停止后 active 不归零 | 控制 WS 清理、下游 abort、后台线程/任务释放 |
