# 本地服务器服务检查与启停手册

> 状态：维护中  
> 最后核验：2026-09-01  
> 目标机器：`yj@192.168.5.17`（主机名 `mj`）

本文用于检查、停止、启动和重启数字人开发验证环境。部署与资源规划见
[本地服务器部署方案](local-server-deployment.md)。这是共享服务器；只操作本文列出的
`dh-*` 服务，不要停止 `monitor-edge`、`monitor-node`、Grafana、VictoriaMetrics、
cAdvisor、DCGM Exporter 等公共监控服务。

## 1. 当前服务清单

下表是 2026-09-01 的核验结果。每次操作前仍应执行第 2 节重新检查，因为运行状态可能变化。

LLM 已于 2026-10-09 迁到 `18001` 并改用 Compose；服务器 `.env` 将 vLLM 显存预算设为
`0.65`，与其他项目共用 GPU 1。部署值见 [LLM 部署说明](../../services/llm-svc/README.md)，
验收与备份见 [迁移记录](../../plans/llm-port-migration.md)。`18000` 当前由其他项目使用，不纳入本项目启停。

| 服务 | 托管方式 | 宿主机端口 | 说明 |
|---|---|---:|---|
| `dh-app.service` | 用户级 systemd | 18080 | FastAPI 网关与编排 |
| `dh-render.service` | 用户级 systemd | 19004 | 原生 MuseTalk 渲染，使用 GPU |
| `dh-flashhead-render.service` | 用户级 systemd | 19005 | SoulX-FlashHead Lite 渲染，使用 GPU；与 `dh-render.service` 互斥 |
| `dh-asr-svc` | Docker Compose | 19001 | ASR HTTP 协议服务 |
| `dh-funasr-runtime` | Docker Compose | 无外部端口 | FunASR CPU Runtime，供 ASR 服务调用 |
| `dh-tts-svc` | Docker Compose | 19003 | CosyVoice TTS，使用 GPU |
| `dh-llm-svc` | Docker Compose | 18001 | vLLM OpenAI 兼容服务，使用 GPU |

三个 systemd 单元都设置了 `MemoryMax` 与 `MemorySwapMax=0`（app 6 GB，两个渲染服务各
20 GB），取值依据与 cgroup 委派前提见
[本地服务器部署方案](local-server-deployment.md) §8.4。服务因超限被 OOM 杀掉时
`journalctl --user -u <unit>` 会记录，`Restart=always` 会拉起，连续失败 300 秒后进入
`failed` 不再重试。

### 1.1 两个渲染服务互斥

`dh-render.service`（MuseTalk）与 `dh-flashhead-render.service`（FlashHead）都占用 GPU，
且同一时刻只应有一个对外提供渲染。两个单元在 `[Unit]` 中互相声明了 `Conflicts=`：

```ini
# dh-render.service
Conflicts=dh-flashhead-render.service

# dh-flashhead-render.service
Conflicts=dh-render.service
```

因此 `systemctl --user start` 其中一个时，systemd 会自动停止另一个，不需要手工先停。
被 systemd 主动停止的一方不会被 `Restart=always` 拉回。

`restart` 同样触发 `Conflicts=`：`systemctl --user restart dh-render.service` 会连带停止正在
运行的 `dh-flashhead-render.service`，反之亦然。重启完一个渲染服务后，另一个不会自动恢复，
需要显式启动——但两者仍不能同时运行。

开机自启同一时刻也只能有一个，而 `Conflicts=` 只约束"同时运行"，管不到 `enabled` 状态。
2026-09-01 早些时候核验到的就是不一致状态：MuseTalk 在跑但 `disabled`，FlashHead 未运行却
`enabled`，服务器重启后默认后端会悄悄换掉。当日复核时两者已统一到 FlashHead
（`active` + `enabled`，MuseTalk `inactive` + `disabled`）。操作前先确认现状：

```bash
systemctl --user is-active dh-render.service dh-flashhead-render.service
systemctl --user is-enabled dh-render.service dh-flashhead-render.service
```

切换默认后端时 `disable` 与 `enable` 必须成对执行，漏掉前者就会重新制造上面的不一致。
用脚本代替手工操作：

```bash
export DH_DEPLOY_HOST=yj@192.168.5.17
deploy/scripts/switch-render-backend.sh flashhead   # 或 musetalk
```

脚本会成对处理两个单元、等待目标端口 `/health` 就绪（模型加载与 idle_loop 生成较慢，
最长等 300 秒），并回显切换后的 active/enabled 状态。手工执行等价于：

```bash
# 默认改为 FlashHead
systemctl --user disable dh-render.service
systemctl --user enable --now dh-flashhead-render.service

# 默认改回 MuseTalk
systemctl --user disable dh-flashhead-render.service
systemctl --user enable --now dh-render.service
```

app 侧没有全局后端开关。`~/.config/digital-human/app.env` 同时配置两个端点：

```bash
DH_RENDER_ENDPOINT=http://127.0.0.1:19004
DH_FLASHHEAD_RENDER_ENDPOINT=http://127.0.0.1:19005
```

实际走哪个端点由会话所选**形象**的 `renderBackend` 字段决定（见
`services/app/src/dh_app/config.py` 的 `render_endpoint_for()`）。因此只启动了 MuseTalk 时，
选中 FlashHead 形象的会话会连不到 19005，反之亦然。切换后端后要同时确认管理后台里
新建会话使用的形象与正在运行的渲染服务是同一后端。

相关目录：

- ASR Compose：`/home/yj/projects/digital-human/services/asr-svc`
- TTS Compose：`/home/yj/projects/digital-human/services/tts-svc`
- 渲染服务代码（两个后端共用）：`/home/yj/projects/digital-human/services/render-svc/src`
- MuseTalk 推理代码：`services/render-svc/vendor/livetalking/`（随仓库分发，见 ADR-0007）
- MuseTalk Python 环境：`~/runtimes/musetalk/`（`.pixi/envs/default/bin/python`）
- MuseTalk 权重与形象：`~/models/render/musetalk/`（`models/` 与 `data/avatars`，即数据根）
- 三者可独立重建，重建步骤见 `deploy/runtimes/musetalk/README.md`
- FlashHead 运行时：`~/projects/SoulX-FlashHead`（`.venv/bin/python`，权重与形象仍在仓库内）
- systemd 用户单元：`~/.config/systemd/user/`
- 服务环境变量：`~/.config/digital-human/`（`app.env`、`render.env`、`flashhead-render.env`）

## 2. 登录并检查

从开发机登录服务器：

```bash
ssh yj@192.168.5.17
```

> 代理注意：服务器通过 `http://192.168.5.5:8890` 访问外网，配置写在 `~/.profile` 里。
> `ssh yj@192.168.5.17 '<命令>'` 这种非交互执行**不读 `~/.profile`**，拿不到代理，
> 访问 GitHub 等外网会超时或报 `curl 16 Error in the HTTP2 framing layer`。
> 需要外网时在命令里自行 `export http_proxy/https_proxy/no_proxy`。同理 `pixi`
> 也不在非交互 `PATH` 中，要用绝对路径 `~/.pixi/bin/pixi`。

### 2.1 一次性状态检查

从开发机一条命令拿到全部状态（只读，不改变任何东西）：

```bash
export DH_DEPLOY_HOST=yj@192.168.5.17
deploy/scripts/check-services.sh
```

除了下面这些检查项，脚本还会比对两个渲染后端的 active 与 enabled 是否一致，
不一致时直接给出提示。等价的手工命令：

```bash
echo "== systemd 服务 =="
systemctl --user --no-pager --full status dh-app.service dh-render.service \
  dh-flashhead-render.service

echo "== 数字人容器 =="
docker ps --filter 'name=dh-' \
  --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'

echo "== 健康检查 =="
for port in 18001 18080 19001 19003 19004 19005; do
  status=$(curl --silent --show-error --output /dev/null \
    --write-out '%{http_code}' --max-time 3 "http://127.0.0.1:${port}/health" || true)
  printf '%s\tHTTP %s\n' "$port" "${status:-连接失败}"
done

echo "== GPU 进程 =="
nvidia-smi
```

健康服务应返回 `HTTP 200`。端口含义如下：

覆盖 `LLM_HOST_PORT` 时，同时同步 `DH_LLM_ENDPOINT`、以下手工检查命令和运行检查脚本的
`LLM_HOST_PORT` 环境变量。

```text
18001  LLM       18080  app       19001  ASR
19003  TTS       19004  render(MuseTalk)
19005  render(FlashHead)
```

`systemctl status` 在服务正常时也可能因为分页器等待输入；按 `q` 退出即可。脚本中的
`--no-pager` 通常会避免进入分页器。

### 2.2 检查端口和日志

```bash
ss -ltnp | grep -E ':(18001|18080|19001|19003|19004|19005)\b' || true

journalctl --user -u dh-app.service -u dh-render.service \
  -u dh-flashhead-render.service -n 100 --no-pager

cd /home/yj/projects/digital-human/services/asr-svc
docker compose logs --tail=100

cd /home/yj/projects/digital-human/services/tts-svc
docker compose logs --tail=100

docker logs --tail=100 dh-llm-svc
```

持续观察日志时可把 `--tail=100` 换成 `--follow --tail=100`，按 `Ctrl+C` 退出日志查看；
这不会停止服务。

## 3. 安全停止全部服务

停止会中断现有对话。先停止网关，阻止新请求进入，再停止渲染和推理下游：

```bash
# 1. 停止流量入口和渲染
systemctl --user stop dh-app.service dh-render.service dh-flashhead-render.service

# 2. 停止 TTS
cd /home/yj/projects/digital-human/services/tts-svc
docker compose stop

# 3. 停止 ASR HTTP 服务和 FunASR Runtime
cd /home/yj/projects/digital-human/services/asr-svc
docker compose stop

# 4. 停止 vLLM
docker stop dh-llm-svc
```

这里使用 `docker compose stop`，会保留容器、网络、模型和持久化数据，适合日常启停。
不要为了普通维护添加 `--volumes`。若确实要移除容器，可在对应 Compose 目录执行
`docker compose down`；它仍不会删除外部模型目录，但比 `stop` 影响更大。

当前两个 systemd 单元处于 `enabled` 状态。`stop` 只停止本次运行；如果还要禁止它们
随用户服务管理器自动启动，执行：

```bash
systemctl --user disable --now dh-app.service dh-render.service \
  dh-flashhead-render.service
```

关闭后验证：

```bash
systemctl --user is-active dh-app.service dh-render.service \
  dh-flashhead-render.service || true
docker ps --filter 'name=dh-'
ss -ltn | grep -E ':(18001|18080|19001|19003|19004|19005)\b' \
  || echo '数字人服务端口已全部关闭'
nvidia-smi
```

## 4. 启动全部服务

先启动下游并确认健康，最后启动 app，避免网关把请求转发给尚未就绪的服务：

```bash
# 1. 启动 ASR
cd /home/yj/projects/digital-human/services/asr-svc
docker compose start

# 2. 启动 TTS
cd /home/yj/projects/digital-human/services/tts-svc
docker compose start

# 3. 启动 LLM 和 render（渲染后端二选一，见 1.1 节）
cd /home/yj/projects/digital-human/services/llm-svc
docker compose up -d --no-deps llm-svc
systemctl --user start dh-render.service              # MuseTalk，19004
# systemctl --user start dh-flashhead-render.service  # FlashHead，19005

# 4. 等待下游健康；每个服务最多等待 5 分钟
check_health() {
  port="$1"
  attempt=1
  while [ "$attempt" -le 150 ]; do
    if curl --fail --silent --show-error --max-time 3 \
      "http://127.0.0.1:${port}/health" >/dev/null; then
      echo "端口 ${port} 已就绪"
      return 0
    fi
    echo "等待端口 ${port} 就绪……"
    sleep 2
    attempt=$((attempt + 1))
  done
  echo "端口 ${port} 在 5 分钟内未就绪" >&2
  return 1
}

# 渲染端口跟随上一步启动的后端：MuseTalk 用 19004，FlashHead 换成 19005
for port in 18001 19001 19003 19004; do
  check_health "$port" || exit 1
done

# 5. 最后启动网关/编排
systemctl --user start dh-app.service
curl --fail http://127.0.0.1:18080/health
```

如果之前执行过 `disable`，希望恢复 systemd 自启时使用：

```bash
systemctl --user enable --now dh-render.service   # 或 dh-flashhead-render.service
systemctl --user enable --now dh-app.service
```

两个渲染单元不要同时 `enable`；`enable` 另一个前先 `disable` 当前那个，命令见 1.1 节。

`docker compose start` 只适用于已有容器。若容器曾被 `down` 移除，应根据
[部署方案](local-server-deployment.md)中的环境变量和构建步骤执行 `docker compose up -d`，
不要在不确认模型目录、GPU 和代理配置的情况下直接重建。

## 5. 重启服务

### 5.1 重启单个服务

```bash
# app
systemctl --user restart dh-app.service

# 渲染：只重启当前在用的那个，重启会连带停止另一个（见 1.1 节）
systemctl --user restart dh-render.service            # MuseTalk，19004
systemctl --user restart dh-flashhead-render.service  # FlashHead，19005

# LLM
docker restart dh-llm-svc

# ASR（两个关联容器一起重启）
cd /home/yj/projects/digital-human/services/asr-svc
docker compose restart

# TTS（只重启进程；改过 dh_tts 代码必须走 5.5 重建镜像）
cd /home/yj/projects/digital-human/services/tts-svc
docker compose restart
```

重启后必须检查对应 `/health`（渲染服务是 19004 或 19005），不要只根据进程或容器显示
`running` 判断服务已就绪。两个渲染服务加载模型各需数秒，`/health` 返回 `HTTP 200` 才算就绪。

### 5.2 更新渲染服务代码后重启

两个渲染服务共用仓库里的同一份 `services/render-svc/src`（各自 env 的 `PYTHONPATH` 都指向
它），只是跑在不同的 Python/CUDA 环境里。改动 `dh_render` 后先同步代码，再重启对应服务。

在开发机的仓库根目录同步，只同步 render-svc，避免影响 app 的代码与仓库外持久化数据：

```bash
# 先 dry-run（-n）确认改动清单
rsync -azn --delete --itemize-changes \
  --exclude '__pycache__/' --exclude '.pytest_cache/' \
  --exclude '.ruff_cache/' --exclude '.venv/' \
  services/render-svc/ \
  yj@192.168.5.17:/home/yj/projects/digital-human/services/render-svc/

# 确认无误后去掉 -n 实际执行
rsync -az --delete --itemize-changes \
  --exclude '__pycache__/' --exclude '.pytest_cache/' \
  --exclude '.ruff_cache/' --exclude '.venv/' \
  services/render-svc/ \
  yj@192.168.5.17:/home/yj/projects/digital-human/services/render-svc/
```

需要连同 app、web 一起更新时，改用[部署方案](local-server-deployment.md)第 8 节的
`--exclude-from=deploy/rsync-excludes.txt` 全仓库同步命令；只改渲染服务时不要用它。

同步后重启并确认健康：

```bash
# MuseTalk
ssh yj@192.168.5.17 'systemctl --user restart dh-render.service'
ssh yj@192.168.5.17 'curl --fail --max-time 3 http://127.0.0.1:19004/health'

# FlashHead
ssh yj@192.168.5.17 'systemctl --user restart dh-flashhead-render.service'
ssh yj@192.168.5.17 'curl --fail --max-time 3 http://127.0.0.1:19005/health'
```

只改渲染代码时不必重启 `dh-app.service`；改了跨进程契约（framing、PTS、采样率、HTTP 协议）
才需要两端一起更新并重启。

修改 `~/.config/digital-human/render.env` 或 `flashhead-render.env` 的内容后，直接 `restart`
即可重新读取 `EnvironmentFile`，不需要 `daemon-reload`；只有改动 `~/.config/systemd/user/`
下的 `.service` 单元文件本身才要先 `systemctl --user daemon-reload`。新增的
`DH_RENDER_*` 变量要同步到服务器上对应的 env 文件，仓库里的
`deploy/systemd/render.env.example` 和 `flashhead-render.env.example` 只是模板，不会自动生效。

### 5.2.1 调整 FlashHead 画面取景

FlashHead 的画面等于送进模型的那张 512×512 参考图。`DH_RENDER_FLASHHEAD_USE_FACE_CROP=true`
会按人脸框外扩 2 倍裁剪，输出只剩头肩；要得到带身体的画面，把它设为 `false` 并换成近似 1:1、
人物居中、取景到胸口或腰部以上的参考图。

```bash
# 1. 关闭人脸裁剪
ssh yj@192.168.5.17 \
  "sed -i 's/^DH_RENDER_FLASHHEAD_USE_FACE_CROP=.*/DH_RENDER_FLASHHEAD_USE_FACE_CROP=false/' \
   ~/.config/digital-human/flashhead-render.env"

# 2. 重启后确认待机循环按新设置重算（日志出现 discarding ... rendered under other settings）
ssh yj@192.168.5.17 'systemctl --user restart dh-flashhead-render.service'
ssh yj@192.168.5.17 'journalctl --user -u dh-flashhead-render.service -n 50 --no-pager | grep idle'
ssh yj@192.168.5.17 'curl --fail --max-time 3 http://127.0.0.1:19005/health'
```

换参考图要在后台重新上传形象，不能覆盖服务器上已有形象目录里的 `source.png`：形象预处理对
已就绪的同名形象直接跳过，不会重新落地素材。

待机循环缓存 `idle_loop.mp4` 旁的 `idle_loop.json` 记录了参考图哈希、裁剪开关、seed 与模型
类型，任何一项对不上都会重算，因此不需要手工删缓存。从没有该指纹文件的旧版本升级上来时，
第一次启动会把所有形象的循环重算一遍。

重算很快：2026-09-02 在目标机实测（lite 模型，`IDLE_SECONDS=4` 即每段 100 帧），第一段含冷启动
约 5.9 秒，其余每段约 2.0 秒，6 个形象合计约 17 秒；从 `restart` 到 `/health` 就绪 40 秒，其中
大头是模型加载而不是重算。加长 `DH_RENDER_FLASHHEAD_IDLE_SECONDS` 会按比例增加这个时间。

### 5.3 更新 app 代码后重启

`dh-app.service` 直接用仓库里的 `services/app/.venv/bin/uvicorn` 启动，rsync 只同步源码，
**不会更新虚拟环境**。因此凡是改动涉及新增或升级依赖，同步后必须先补装依赖再重启：

```bash
ssh yj@192.168.5.17 'cd /home/yj/projects/digital-human/services/app && ~/.local/bin/uv sync --extra dev'
ssh yj@192.168.5.17 'systemctl --user restart dh-app.service'
ssh yj@192.168.5.17 'curl --fail --max-time 3 http://127.0.0.1:18080/health'
```

服务器上的 venv 是带 dev 附加组装的，因此用 `--extra dev` 而不是裸 `uv sync`，
后者会把 `pytest`、`ruff` 一并卸载。`--dry-run` 可以先确认会发生什么改动。

跳过这一步的典型症状是启动即失败循环：日志里每隔几秒重复同一段 `ModuleNotFoundError`，
而代码在开发机上完全正常（2026-08-31 的 `aiofiles` 缺失即为此因）。

### 5.4 更新 ASR 服务代码后重建镜像

asr-svc 跑在容器里，改动 `dh_asr` 后必须重建镜像，`docker compose restart` 不会生效：

```bash
# 开发机：同步代码
rsync -az --delete --itemize-changes \
  --exclude '__pycache__/' --exclude '.pytest_cache/' \
  --exclude '.ruff_cache/' --exclude '.venv/' --exclude '.env' \
  --exclude 'runtime-resources/' \
  services/asr-svc/ \
  yj@192.168.5.17:/home/yj/projects/digital-human/services/asr-svc/

# 服务器：重建并重启。--no-deps 让 FunASR Runtime 不被连带重建，省去重新加载模型
ssh yj@192.168.5.17 'cd /home/yj/projects/digital-human/services/asr-svc \
  && docker compose build asr-svc && docker compose up -d --no-deps asr-svc'
ssh yj@192.168.5.17 'curl --fail --max-time 3 http://127.0.0.1:19001/health'
```

两个 `--exclude` 都不可省略：`.env` 承载 `ASR_MODEL_DIR` 与 `ASR_PYTHON_IMAGE`，
被覆盖或删除后下一次 `docker compose` 调用会把热词挂载源建成空目录、热词静默失效
（见 asr-svc README）；`runtime-resources/` 是模型与热词的默认落盘位置，
`--delete` 会连同已下载的模型一起删掉。

### 5.5 更新 TTS 服务代码后重建镜像

tts-svc 的 Dockerfile 把源码 `COPY` 进镜像后 `pip install`，因此和 asr-svc 一样，改动
`dh_tts` 后必须重建镜像，`docker compose restart` 只会用旧代码重新拉起进程。

```bash
# 开发机：同步代码
rsync -az --delete --itemize-changes \
  --exclude '__pycache__/' --exclude '.pytest_cache/' \
  --exclude '.ruff_cache/' --exclude '.venv/' --exclude '.env' \
  --exclude 'runtime-resources/' \
  services/tts-svc/ \
  yj@192.168.5.17:/home/yj/projects/digital-human/services/tts-svc/
```

服务器上这个目录**没有 `.env`**，compose 变量全靠命令行传入，两条命令都不能省略参数：
`build` 缺 `TTS_PYTORCH_IMAGE` 会去拉公网 PyTorch 基础镜像；`up` 缺 `TTS_MODEL_DIR` /
`TTS_VOICES_DIR` 会回落到 compose 默认的 `./runtime-resources/*`，把模型和音色挂成空目录。

```bash
ssh yj@192.168.5.17 'cd /home/yj/projects/digital-human/services/tts-svc \
  && TTS_PYTORCH_IMAGE=zxkj/python:3.11.8-v0.0.1 \
     TTS_HTTP_PROXY=http://192.168.5.5:8890 \
     TTS_HTTPS_PROXY=http://192.168.5.5:8890 \
     TTS_NO_PROXY=localhost,127.0.0.1,192.168.5.0/24 \
     docker compose build tts-svc'

ssh yj@192.168.5.17 'cd /home/yj/projects/digital-human/services/tts-svc \
  && TTS_MODEL_DIR=/home/yj/models/tts \
     TTS_VOICES_DIR=/home/yj/config/tts-voices \
     TTS_CACHE_DIR=/home/yj/models/tts/modelscope-cache \
     TTS_GPU_DEVICE_ID=0 \
     TTS_HTTP_PROXY=http://192.168.5.5:8890 \
     TTS_HTTPS_PROXY=http://192.168.5.5:8890 \
     TTS_NO_PROXY=localhost,127.0.0.1,192.168.5.0/24 \
     docker compose up -d'

ssh yj@192.168.5.17 'curl --fail --max-time 3 http://127.0.0.1:19003/health'
```

基础层全部命中缓存时重建约 15 秒，容器重新加载 CosyVoice 后约 10 秒内 `/health` 返回 200。
挂载是否正确可用 `docker inspect dh-tts-svc --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{println}}{{end}}'` 复核。

### 5.6 重启整套服务

整套重启应执行第 3 节的“安全停止”，再执行第 4 节的“启动全部服务”。这样能保持
入口最后启动，并清理旧会话、媒体队列和 GPU 推理进程。

## 6. 常见问题

### 容器显示运行，但健康检查失败

```bash
docker inspect --format '{{.State.Status}} {{.State.Health.Status}}' dh-tts-svc
docker logs --tail=200 dh-tts-svc
```

将容器名替换为 `dh-asr-svc`、`dh-funasr-runtime` 或 `dh-llm-svc`。vLLM 加载权重
耗时较长，刚启动时端口可能尚未就绪。

### systemd 服务启动失败

```bash
systemctl --user status dh-app.service dh-render.service \
  dh-flashhead-render.service --no-pager
journalctl --user -u dh-app.service -u dh-render.service \
  -u dh-flashhead-render.service -n 200 --no-pager
```

配置变更后先重新加载单元，再重启：

```bash
systemctl --user daemon-reload
systemctl --user restart dh-render.service dh-app.service
# FlashHead 实例把 dh-render.service 换成 dh-flashhead-render.service
```

`Restart=always` 会在崩溃后每 5 秒拉起进程，日志里反复出现同一段 traceback 说明是启动失败
循环而不是偶发异常，此时看第一次失败的完整堆栈。

### 会话或形象预处理连不上渲染服务

先确认想用的后端确实在运行：`19004` 对应 MuseTalk，`19005` 对应 FlashHead，同一时刻只有
一个会返回 `HTTP 200`。app 按形象的 `renderBackend` 选择端点（见 1.1 节），所以选中
FlashHead 形象但只启动了 MuseTalk 时，会话建立和形象预处理都会失败在连接 `19005` 上。
处理办法是改用与当前运行后端一致的形象，或按 1.1 节切换渲染服务。

### 渲染自测提示 render capacity exhausted

`received 1013 ... render capacity exhausted` 表示所选渲染实例的并发额度已用完。
默认额度是 1，对话页即使待机也持续占用连接；FlashHead 的有状态模型管线要求
`DH_RENDER_MAX_CONCURRENCY=1`，不能通过调高该值解决。

停止自测或连续重跑也可能触发：旧版 app 会在服务端模型线程回收前释放自测闸门，
建流等待 `session.ready` 时取消还可能遗漏连接关闭。修复后的 app 在回收期间返回
`409` 或 SSE `CONFLICT`，等待服务端正常关闭后才完成自测；真正满额则提示可重试的
`RENDER_BUSY`。更新 app 即可生效，不需要调整 render 并发配置。

先结束该后端的对话会话并等待上一次自测回收，检查对应实例：

```bash
# FlashHead；MuseTalk 改用 19004 和 dh-render.service
curl --fail http://127.0.0.1:19005/health
journalctl --user -u dh-flashhead-render.service -n 100 --no-pager
```

`activeStreams` 是注册中的连接数，回收阶段可能已变为 0，但额度仍由清理中的模型 session
占用；形象待机循环生成也会临时占用额度。若确认没有真实会话、长时间等待后仍然满额，
可在维护窗口重启对应 render 服务回收旧版 app 留下的连接，再重试自测。

### GPU 显存没有释放

```bash
nvidia-smi
docker ps --filter 'name=dh-'
systemctl --user is-active dh-render.service dh-flashhead-render.service
```

先确认仍占用显存的 PID 和服务归属。共享服务器上可能有其他用户的 GPU 任务；不要使用
`killall python`、`pkill -f python` 或重启 Docker daemon，这些操作会影响他人服务。

### 只关闭高显存服务

当前主要 GPU 服务是 LLM、render 和 TTS，可单独停止：

```bash
docker stop dh-llm-svc dh-tts-svc
systemctl --user stop dh-render.service dh-flashhead-render.service
```

ASR 当前使用 CPU。如 app 继续运行，其相关请求会因下游不可用而失败，因此长期释放 GPU
时也建议同时停止 `dh-app.service`。
