# app — 编排与网关服务

控制 WebSocket + WebRTC gateway、orchestrator 和媒体转发。**全系统唯一有状态服务**；RAG 尚待实现。

完整接口说明见[后端接口参考](../../docs/backend/api-reference.md)；跨端和下游权威契约位于 [`shared/schemas/`](../../shared/schemas/)。

## 已实现

| 模块 | 说明 |
|---|---|
| `media/framing.py` | 二进制分帧 `[1B type][8B pts][4B len][payload]` |
| `media/transport.py` | 浏览器媒体传输抽象 |
| `media/rtc_transport.py` | WebRTC 双 DataChannel、代际隔离和队列驱逐 |
| `media/backpressure.py` | 背压丢帧：只丢非关键帧，音频与 IDR 永不丢 |
| `pipeline/segmenter.py` | LLM 流式分句，首句抢首帧 |
| `pipeline/fsm.py` | 会话状态机 |
| `pipeline/interrupt.py` | 打断控制 + 代际号 + 截断点记录 |
| `pipeline/orchestrator.py` | 会话入口、打断、播放确认和组件生命周期协调 |
| `pipeline/input_pipeline.py` | 麦克风 PCM→ASR/VAD 事件流 |
| `pipeline/reply_pipeline.py` | LLM→分句→TTS→会话级持续 render 发言流 |
| `pipeline/render_relay.py` | 持续 render 连接、媒体转发和代际切换 |
| `pipeline/telemetry.py` / `admin/latency.py` | 事件发生时的单调计时、按轮关联与首输出延迟聚合 |
| `pipeline/runtime.py` / `state.py` | 会话运行时状态与状态消息推送 |
| `clients/` | ASR/render 全双工 WebSocket、LLM/TTS HTTP 流客户端 + abort；render 按形象后端路由 |
| `api/ws.py` | `/ws/control` + `POST /api/webrtc/offer/{sid}` |
| `api/admin.py` | `/api/admin/*` 管理 API、鉴权、资源与会话查询 |
| `admin/` | SQLite 元数据、异步会话记录、形象预处理任务、审计、默认资源与人设快照 |

## 待实现

`rag/`、浏览器实际首播及端到端遥测。各模型服务需要按
[`shared/schemas/inference-http-protocol.md`](../../shared/schemas/inference-http-protocol.md)
实现推理端；app 侧接入与 mock 测试已经完成。

## 开发

```bash
uv sync --extra dev
uv run pytest
uv run uvicorn dh_app.main:app --reload --port 18080
```

## 管理后台

管理后台构建后由 app 同源托管在 `/admin`。首次使用前执行迁移并生成管理员密码哈希：

```bash
uv run alembic upgrade head
uv run python -c "from argon2 import PasswordHasher; print(PasswordHasher().hash(input('Password: ')))"
```

把输出写入 `DH_ADMIN_PASSWORD_HASH`，同时设置 `DH_ADMIN_USERNAME` 和随机的
`DH_ADMIN_SESSION_SECRET`。缺少任一项时，对话链路仍可运行，但后台登录返回 503。
开发环境另行执行 `cd web && pnpm dev:admin`，然后访问
<http://localhost:5274/admin/>。`5273` 是对话客户端端口。生产先执行
`pnpm --filter admin build`，再通过 app 同源地址的 `/admin/` 访问。
已有数据库升级到逐轮延迟版本时，先执行 `uv run alembic upgrade head`，再重启 app。
迁移只增加可空计时字段，保留历史文本和事件；旧记录不回填耗时。
若升级后 `/api/admin/overview` 或会话详情报 500，且日志显示
`no such column: admin_conversation_events.elapsed_ms`，说明数据库仍未迁移。
在 app 的相同环境和数据库配置下执行上述迁移；`--reload` 和启动时的建表不会更新已有表。

SQLite 与上传资产默认写入 `services/app/data/`，仅用于本地开发。生产必须通过
`DH_ADMIN_DATABASE_URL` 和 `DH_ADMIN_ASSET_DIR` 改为仓库外持久化路径，避免代码同步、回滚或
`rsync --delete` 覆盖业务数据。使用 rsync 部署仓库时传入根目录下的排除文件：

```bash
rsync -az --delete --exclude-from=deploy/rsync-excludes.txt ./ user@server:/path/to/project/
```

pytest 在导入应用前会强制使用进程独立的临时数据库与素材目录，不读取开发或生产数据库。

同网段开发可使用 host ICE candidate。跨 NAT 或受限网络通过
`DH_WEBRTC_ICE_SERVERS` 配置 STUN/TURN JSON；生产 TURN 应使用短期凭据。

render WebSocket 随浏览器会话建立并持续输出视频；静默、聆听和思考复用同一待机帧序列，
说话时在同一编码时间线上切换为所选渲染后端的结果。正常 `speak.stop(finished)` 不清空浏览器
媒体；客户端排空到最终 PTS 后确认完成。

形象资源记录 `renderBackend=musetalk|flashhead`。app 分别使用 `DH_RENDER_ENDPOINT` 和
`DH_FLASHHEAD_RENDER_ENDPOINT` 路由形象预处理、会话 WebSocket 和 abort。该值在
`session.start` 时快照，运行期不跟随管理端修改。
