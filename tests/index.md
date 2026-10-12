# 测试策略与验证边界

本目录既是跨系统测试资产的预留位置，也是验证口径入口。当前可执行自动化测试主要位于各实现包内部；不要把空的根级目录描述成已经具备的测试能力。

## 当前自动化检查

| 范围 | 位置 | 命令 | 当前覆盖 |
|---|---|---|---|
| 后端 | `services/app/tests/` | `cd services/app && uv run pytest` | 状态机、分句、打断、framing、背压、WebRTC、编排、控制 WebSocket、admin 鉴权与资源管理、服务自测 SSE 与 PCM 解析、逐轮延迟聚合/迁移及打点代际隔离 |
| 后端静态检查 | `services/app/` | `cd services/app && uv run ruff check .` | Python 风格与基础静态规则 |
| 前端类型 | `web/` | `cd web && pnpm typecheck` | 客户端和共享包类型 |
| 前端构建 | `web/` | `cd web && pnpm build` | Vite/CSS/依赖与生产构建 |
| 前端单测 | `web/admin/`、`web/packages/shared/` | `cd web && pnpm -r test` | admin API 客户端与 SSE 解析、共用 UI（含选择器/日历键盘、焦点与 Esc 层级）、资源、默认绑定与人设页、会话筛选组合/时间转换/清除、逐轮延迟展示和详情轮询生命周期、服务自测资源选择/清除/空态及驱动方式请求体、`VideoRenderer` 解码门禁 |
| ASR 服务 | `services/asr-svc/tests/` | `cd services/asr-svc && uv run pytest` | PCM 拆包/粘包、结果映射、VAD、abort 与桥接生命周期 |
| ASR 静态检查 | `services/asr-svc/` | `cd services/asr-svc && uv run ruff check .` | Python 风格与基础静态规则 |
| TTS 服务 | `services/tts-svc/tests/` | `cd services/tts-svc && uv run pytest` | 请求校验、音色配置、PCM 流和 abort 注册表 |
| TTS 静态检查 | `services/tts-svc/` | `cd services/tts-svc && uv run ruff check .` | Python 风格与基础静态规则 |
| render 服务 | `services/render-svc/tests/` | `cd services/render-svc && uv run pytest` | 请求校验、媒体记录 framing、流式响应生命周期、FlashHead PCM chunk 与打断代际隔离 |
| render 静态检查 | `services/render-svc/` | `cd services/render-svc && uv run ruff check .` | Python 风格与基础静态规则 |

`pnpm lint` 目前不是可用门禁，因为子包尚未配置对应脚本。

## 根级测试资产

- [`e2e/browser-acceptance.md`](e2e/browser-acceptance.md)：真实 Chrome/Edge、麦克风、GPU 服务的人工全链路验收步骤与报告模板；自动化套件尚未建立。
- `latency/`：预留首帧、打断和音画同步测量，当前没有可执行套件。
- `eval/`：预留 ASR、RAG 和对话质量评测集，当前没有评测数据。

## 按变更范围选择验证

| 变更 | 必做验证 |
|---|---|
| 后端普通行为 | 相关 pytest + Ruff |
| 会话、编排、传输、framing、打断 | 完整 pytest + Ruff |
| 前端或共享 TypeScript | typecheck；改动 admin/shared 逻辑时加 `pnpm -r test` |
| CSS、依赖、Vite、构建配置 | typecheck + build |
| 协议 | schema 校对 + 后端完整 pytest + 前端 typecheck/build + 两端回归测试 |
| 首帧、背压、打断延迟 | 自动化检查 + 明确记录尚需的实机/GPU/延迟测试 |

## 验证报告要求

交付说明应列出实际执行的命令及结果。未运行或尚不存在的测试不得声称通过；依赖真实模型、GPU、麦克风或浏览器时，应明确环境、样本、指标口径和未覆盖风险。
