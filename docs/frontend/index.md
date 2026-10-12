# 前端架构

> 实现位置：`web/client/`、`web/admin/`、`web/packages/shared/`
> 技术栈：React 19、TypeScript、Vite、Tailwind CSS v4、Zustand、TanStack Query、WebCodecs、Web Audio API

## 职责边界

浏览器端负责采集麦克风音频、维护控制与媒体双通道、展示服务端会话状态、播放 PCM 音频并解码 H.264 视频。业务会话状态由服务端持有，前端不自行推断权威状态。

## 不可破坏的约束

- 控制 JSON 使用独立 WebSocket；高频媒体使用 WebRTC audio/video DataChannel，打断不能排在媒体队列之后。
- 有语音时音频是播放主时钟；静默时视频使用 AudioContext 墙钟继续推进。视频早到则等待，晚到则丢弃非关键帧追赶。
- 打断时立即停止音频排期、清空视频队列并重置解码器。
- 解码器 configure/reset 后必须丢弃非关键帧，直到新媒体代际的首个 IDR 到达；打断时先拒绝旧媒体代际，避免跨通道迟到帧进入新解码器。
- 正常说完只重置音频锚点，保留持续视频队列、解码器和会话 PTS。
- 媒体热路径避免 React 重渲染和多余对象分配；动效优先使用 `transform` 和 `opacity`。
- 青绿表示输入/识别，琥珀表示推理/合成/输出；保留 `prefers-reduced-motion`。
- 输出音量由 `AudioPlayer` 的 `GainNode` 在播放图内调节；静音与音量改变不得暂停、重排或重建音频源，以免改变 PTS 和视频同步主时钟。
- 麦克风依赖 HTTPS 或 localhost，目标浏览器为支持 WebCodecs 的 Chrome/Edge。
- AudioWorklet 必须经 Vite 的 `?url` 解析地址，且该文件不得被内联：写死 `/mic-worklet.js`
  在 admin 的 `base: '/admin/'` 下会 404，内联成 `data:` URI 则在严格 CSP 下被
  `addModule()` 拒绝。两个 app 的 `vite.config.ts` 都显式关闭了它的内联。
- 管理后台里播放媒体时，`AudioContext` 必须在用户手势内创建，并在组件卸载时
  连同解码器一起释放，否则切页后仍会占着后端渲染会话与 GPU。

## 主要模块

| 模块 | 职责 |
|---|---|
| `client/hooks/useConversation.ts` | 会话连接、事件编排与资源释放 |
| `shared/media/AudioCapture.ts` | AudioWorklet 采集与 16kHz PCM 上行 |
| `shared/media/AudioPlayer.ts` | 24kHz PCM 排期、播放进度和不影响排期的输出增益控制 |
| `shared/media/VideoRenderer.ts` | H.264 WebCodecs 解码与 Canvas 呈现 |
| `shared/media/SyncClock.ts` | 说话时以音频 PTS、静默时以墙钟驱动视频同步 |
| `packages/shared` | 协议类型、framing、`RtcTransport` 和媒体代际过滤 |

媒体四件套位于 `web/packages/shared/src/media/`，以 `@dh/shared/media` 子路径导出，
由对话客户端与管理后台的服务自测页共用。它刻意不进 `@dh/shared` 根导出：
`VideoRenderer` 依赖 WebCodecs 全局类型，走根导出会让所有消费者的类型图被迫拉进这些声明。

WebRTC 当前使用 SCTP DataChannel 而非 RTP Track，因此应用层音频主时钟、WebCodecs 和
打断清理仍是必要组件。更完整的结构与传输决策见[系统架构规格](../architecture/system-specification.md)
及 [ADR-0002](../architecture/decisions/0002-webrtc-datachannel-media.md)。本地运行方式见
[`web/client/README.md`](../../web/client/README.md)。

## 管理后台

`web/admin/` 是独立 React 应用，生产由 app 同源托管在 `/admin`，不进入对话端媒体热路径。
后台使用 TanStack Query 管理服务端状态并按路由懒加载；视觉采用浅色纸面控制室，同时保留
青绿表示输入/健康、琥珀表示输出/处理中的语义。运行方式见
[`web/admin/README.md`](../../web/admin/README.md)。

`/admin` 是 FastAPI 的 SPA 托管路径，Vite `base: '/admin/'` 与 BrowserRouter
`basename="/admin/"` 必须一致，包含末尾斜杠。总览链接、登录后跳转和兜底跳转均使用
`/admin/`，避免导航生成 `/admin` 后刷新触发 Vite 的 base URL 错误；开发端口沿用此路径，
以保持开发和生产的路由、资源地址一致。
侧栏底部只保留位于容器内部的展开/收起按钮，品牌区和底部不收缩，导航列表在短窗口下
单独滚动；移动端继续使用导航抽屉。

形象页的后端筛选与创建表单默认选择 SoulX-FlashHead Lite，使用 `components/Select.tsx`
封装的 Radix UI Select 管理键盘、焦点与 Portal 弹层；选项文字和辅助说明分开，表单仍通过
`name="renderBackend"` 提交。弹层使用独立层级并避让视口边缘，Esc 被弹层处理后不再触发
外层 Modal 关闭。切换创建后端会重建文件输入并释放本地预览 URL。形象卡片使用 4:3
预览区，图片通过 `object-fit: contain` 完整展示，不做悬停放大裁切；素材预览保持后台内打开。

系统与审计页的默认形象、音色和知识库也复用该 Select，选项名称和资源 ID 分行展示。
`ResourceSelect` 过滤未启用或未就绪的资源，并保留不可选的当前绑定显示；没有可选资源时
禁用选择器，空绑定通过占位提示。选择器保持受控，仅更新草稿，保存仍向 `/defaults` 提交原有 ID 字段。

会话记录的状态筛选复用 Select；日期时间使用 `components/DateTimePicker.tsx`，由 Radix UI
Popover 与 DayPicker 组合，中文日历支持键盘导航，弹层避让视口边缘，Esc 关闭后恢复焦点。
高度不足时仅日历区域滚动，时间输入与清除/确定按钮保持可见。
日期使用浏览器本地时区与分钟精度，首次选日期默认 00:00，更换日期保留时分；选择立即筛选，
清除会移除时间参数。查询继续将本地 datetime 转为 UTC ISO，“全部状态”映射为空状态值。
“只看错误”使用 `components/Checkbox.tsx` 封装的 Radix UI Checkbox，保持布尔筛选语义。
筛选条支持换行，窄屏纵向排列；这些组件不进入对话端媒体路径。

会话记录详情按轮将用户提问、数字人回复和首输出延迟表放在同一组。表格显示分段与累计
毫秒值，支持 0、等待中、不适用和未采集；语音累计从 app 收到 VAD 结束开始，文本从有效
输入收到开始，欢迎语从启动开始。旧记录及未关联文本仍可阅读。原始阶段事件时间线保留。
计时由详情 API 的 `rounds` 聚合，前端不从 UTC 重新计算。详情仅挂载在打开的抽屉中，
运行时每 5 秒刷新，ended/abandoned 或存在 endedAt 时停止；关闭后卸载停止轮询。
查看会话按钮可用键盘进入；Esc 关闭详情并将焦点恢复到来源按钮。

后台的「服务自测」页（`/admin/debug`）会对四个推理服务各跑一次真实推理，
是唯一进入媒体路径的管理页：TTS 与渲染自测复用 `@dh/shared/media` 的播放器、
视频渲染器与同步时钟，ASR 自测复用同一个麦克风采集器。接口与事件见
[后端接口参考 §3.3](../backend/api-reference.md)，取舍见
[ADR-0008](../architecture/decisions/0008-admin-debug-sse.md)。

自测页的 TTS 音色、渲染形象/音色和驱动方式统一使用共用 Select。资源选择由
`pages/debug/DebugResourceSelect.tsx` 封装占位、加载/失败/空态和清除选项，资源名称与 ID
分行展示，形象辅助行包含渲染后端。界面内部使用带前缀的选项值以区分资源和清除操作，
回调仍返回原始资源 ID；面板保持原有就绪资源过滤与 TTS/静音请求字段。停止、切页卸载、
媒体释放和流式消费逻辑保持原有实现。应用源代码中的业务下拉框均复用 Select，
原生控件的通用字体/焦点规则保留，旧业务原生下拉框样式已清理。

开发时对话客户端使用 `5273`，Admin 使用独立的 `5274`：

| 应用 | 开发命令 | 访问地址 |
|---|---|---|
| 对话客户端 | `pnpm dev` | `http://localhost:5273/` |
| Admin | `pnpm dev:admin` | `http://localhost:5274/admin/` |

生产不使用这两个 Vite 开发端口；Admin 构建产物由 FastAPI 在 `/admin/`
托管。页面打开后如出现 `ADMIN_NOT_CONFIGURED`，表示后端管理员环境变量未配置，
与 Admin Vite 服务器是否可达无关。

## 变更检查

前端或共享 TypeScript 变更至少运行 `pnpm typecheck`；依赖、CSS、Vite 或构建链变更再运行 `pnpm build`。协议字段或媒体 framing 变更还必须同步 [`shared/schemas/`](../../shared/schemas/)、后端处理和两端测试。
