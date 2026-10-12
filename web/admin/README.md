# admin — 私有管理控制台

React 19 + TypeScript + Vite + Tailwind v4 管理后台，覆盖运行总览、形象、音色、知识库、
人设版本、会话记录、服务自测、任务状态、默认资源和审计日志。

```bash
cd web
pnpm install
DH_APP_ORIGIN=http://127.0.0.1:18080 pnpm dev:admin
```

开发地址为 <http://localhost:5274/admin/>，`/api` 代理到 app。`5273` 是对话
客户端的开发端口，不会提供 Admin；不要使用 `http://localhost:5273/admin`。
总览地址保留末尾斜杠，Router basename 与 Vite base 均为 `/admin/`。
若旧地址 `/admin` 已显示 Vite 的 public base URL 提示，先访问上面的 `/admin/` 地址。

开发时需同时保持后端和 Admin Vite 服务器运行：

```bash
# 终端 1
cd services/app
uv run uvicorn dh_app.main:app --reload --port 18080

# 终端 2
cd web
pnpm dev:admin
```

如果页面可打开但显示“管理后台鉴权尚未配置”或 API 返回
`ADMIN_NOT_CONFIGURED`，需在后端设置 `DH_ADMIN_USERNAME`、
`DH_ADMIN_PASSWORD_HASH` 和 `DH_ADMIN_SESSION_SECRET` 后重启 app；项目不提供默认密码。

生产执行 `pnpm --filter admin build` 后，FastAPI 在后端同源地址的
`/admin`（例如 <http://localhost:18080/admin/>）提供构建结果，不需要 5274 端口。

上传形象会自动提交给 render-svc 执行 MuseTalk 预处理，页面轮询展示 `processing`、`ready`
或 `failed`。音色上传后由 app 异步注册到 tts-svc，参考文本选填，并自动刷新为 `ready` 或
`failed`；音色列表使用服务端分页。知识库在处理器接入前仍显示
`PROCESSOR_NOT_CONFIGURED`。未处理资源
不能设为会话默认值。

## 会话逐轮延迟

会话详情将每轮问答和首输出延迟放在一起：ASR 确认、LLM 首字、首句、合成启动、TTS
首块、渲染首音频和首帧，同时显示分段与累计毫秒值。语音累计起点是 app 收到 VAD 结束，
文本是有效输入收到，欢迎语是启动时刻。阶段可重叠，不可相加；数据不是浏览器实际首播
或 GPU 纯推理时间。旧记录、未明确关联的 VAD 和缺失打点显示未采集，跳过阶段显示不适用。
详情打开期间每 5 秒刷新，结束或关闭后停止；键盘可打开会话并用 Esc 关闭返回来源按钮。

## 服务自测页

`/admin/debug` 对 ASR、LLM、TTS、数字人渲染各跑一次**真实**推理，用来定位是哪一段不通、
哪一段慢；`/api/admin/services` 的 `/health` 探活回答不了这类问题。

这是唯一进入媒体路径的管理页：TTS 与渲染面板复用 `@dh/shared/media` 的 `AudioPlayer`、
`VideoRenderer` 与 `SyncClock`，ASR 面板复用同一个 `AudioCapture` —— 听到和看到的
与对话客户端一致。因此有两条环境要求：

- 渲染面板需要支持 WebCodecs 的 Chrome / Edge 94+，否则页面直接说明而不是静默失败。
- 麦克风录音需要 https 或 localhost 安全上下文，否则录音按钮为禁用态。

自测会真实占用 GPU。渲染自测同一时刻只允许一个（第二个请求返回 409），页面会显示
当前有几个真实会话在跑。切换标签页或离开页面会立即中止请求并释放后端渲染会话。

接口与 SSE 事件表见[后端接口参考 §3.3](../../docs/backend/api-reference.md)，
传输与鉴权的取舍见 [ADR-0008](../../docs/architecture/decisions/0008-admin-debug-sse.md)。

## 共享 UI 组件

页面级交互统一走 `src/components/ui.tsx`，新增页面直接复用，不要另起一套：

| 组件 | 职责 |
|---|---|
| `Modal` | 弹窗外壳：遮罩点击与 Esc 关闭、`aria-modal` 与标题关联；传 `onSubmit` 时渲染为表单 |
| `ConfirmDialog` | 破坏性操作确认，支持不可执行原因、错误信息与进行中状态；不要改用 `window.confirm` |
| `QueryState` | react-query 结果的 加载 / 错误 / 空态 / 数据 分支 |
| `Pager` | 分页控件，单页数据量以内自动隐藏 |
| `SearchBox` | 列表搜索输入框 |
| `Select` | 基于 Radix UI Select 的共用下拉框：键盘导航、焦点恢复、外部点击与 Esc 关闭、Portal 定位、占位及表单字段；用于形象页、系统默认资源、会话状态筛选与服务自测 |
| `DateTimePicker` | 基于 Radix UI Popover 与 DayPicker 的中文日历及分钟级时间输入，支持清除、键盘导航与焦点恢复，受控值为本地 datetime |
| `Checkbox` | 基于 Radix UI Checkbox 的布尔勾选控件，与选择器共用边框、焦点与青绿选中态 |
| `MediaPreview` | 按 MIME 类型渲染图片、视频、音频或不可预览提示 |

数字人形象页的后端筛选与创建表单默认使用 SoulX-FlashHead Lite，列表仍可切换 MuseTalk
或全部后端。筛选变化回到第一页；创建时切换后端会清空已选文件并同步文件格式提示。
卡片参考图按原比例完整展示，鼠标或键盘可打开完整预览；下拉框内 Esc 优先关闭选项列表，
再次按 Esc 关闭创建弹窗。此默认值仅影响形象管理界面，不改变会话默认资源绑定。

系统与审计页的默认形象、音色和知识库使用同一选择器，选项按名称和 ID 分行展示，
仅启用且已就绪的资源可选。当前绑定不在可选列表时仍保留显示；无可选资源时禁用选择器，
无绑定时显示占位。只有选择后点击“保存默认绑定”才提交新的资源 ID。

会话记录页的状态、开始/结束时间和“只看错误”使用上述共用控件。日期按浏览器本地时区
选择并转换为 UTC ISO 查询；首次选日期默认 00:00，更换日期保留时分，选择后立即筛选，
清除后移除对应时间条件。窄屏纵向排列，日历与下拉框均避让视口边缘。

服务自测页的 TTS 音色、渲染形象/音色和驱动方式也复用 Select；资源名称、ID 分行展示，
形象同时显示渲染后端。资源加载中、失败和无可用资源时显示禁用提示；可清除选择，
只有启用且已就绪的资源可选。驱动方式切换保持对应字段和提交格式，选择资源后仍须点击
运行按钮才发起自测。应用源代码中的业务下拉框已全部统一，旧原生下拉框专用样式已清理。

流式接口不能用 `api()`（它固定 `await response.json()`）。走 `src/sse.ts` 的
`debugStream()`，它与 `api()` 共用同一份 CSRF 令牌与错误约定。
