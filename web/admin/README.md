# admin — 私有管理控制台

React 19 + TypeScript + Vite + Tailwind v4 管理后台，覆盖运行总览、形象、音色、知识库、
人设版本、会话记录、任务状态、默认资源和审计日志。

```bash
cd web
pnpm install
DH_APP_ORIGIN=http://127.0.0.1:18080 pnpm dev:admin
```

开发地址为 <http://localhost:5274/admin/>，`/api` 代理到 app。`5273` 是对话
客户端的开发端口，不会提供 Admin；不要使用 `http://localhost:5273/admin`。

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

## 共享 UI 组件

页面级交互统一走 `src/components/ui.tsx`，新增页面直接复用，不要另起一套：

| 组件 | 职责 |
|---|---|
| `Modal` | 弹窗外壳：遮罩点击与 Esc 关闭、`aria-modal` 与标题关联；传 `onSubmit` 时渲染为表单 |
| `ConfirmDialog` | 破坏性操作确认，支持不可执行原因、错误信息与进行中状态；不要改用 `window.confirm` |
| `QueryState` | react-query 结果的 加载 / 错误 / 空态 / 数据 分支 |
| `Pager` | 分页控件，单页数据量以内自动隐藏 |
| `SearchBox` | 列表搜索输入框 |
| `MediaPreview` | 按 MIME 类型渲染图片、视频、音频或不可预览提示 |
