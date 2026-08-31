# 本地服务器服务检查与启停手册

> 状态：维护中  
> 最后核验：2026-08-31  
> 目标机器：`yj@192.168.5.17`（主机名 `mj`）

本文用于检查、停止、启动和重启数字人开发验证环境。部署与资源规划见
[本地服务器部署方案](local-server-deployment.md)。这是共享服务器；只操作本文列出的
`dh-*` 服务，不要停止 `monitor-edge`、`monitor-node`、Grafana、VictoriaMetrics、
cAdvisor、DCGM Exporter 等公共监控服务。

## 1. 当前服务清单

下表是 2026-08-31 的核验结果。每次操作前仍应执行第 2 节重新检查，因为运行状态可能变化。

| 服务 | 托管方式 | 宿主机端口 | 说明 |
|---|---|---:|---|
| `dh-app.service` | 用户级 systemd | 18080 | FastAPI 网关与编排 |
| `dh-render.service` | 用户级 systemd | 19004 | 原生 MuseTalk 渲染，使用 GPU |
| `dh-flashhead-render.service` | 用户级 systemd | 19005 | SoulX-FlashHead Lite 渲染，使用 GPU；与 `dh-render.service` 互斥 |
| `dh-asr-svc` | Docker Compose | 19001 | ASR HTTP 协议服务 |
| `dh-funasr-runtime` | Docker Compose | 无外部端口 | FunASR CPU Runtime，供 ASR 服务调用 |
| `dh-tts-svc` | Docker Compose | 19003 | CosyVoice TTS，使用 GPU |
| `dh-llm-svc` | 独立 Docker 容器 | 18000 | vLLM OpenAI 兼容服务，使用 GPU |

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

开机自启同一时刻也只能有一个：当前 `dh-render.service` 为 `enabled`，
`dh-flashhead-render.service` 为 `disabled`。切换默认后端时两条命令成对执行：

```bash
# 默认改为 FlashHead
systemctl --user disable dh-render.service
systemctl --user enable --now dh-flashhead-render.service

# 默认改回 MuseTalk
systemctl --user disable dh-flashhead-render.service
systemctl --user enable --now dh-render.service
```

切换后需确认 `services/app` 的 `DH_RENDER_BACKEND` 及对应端点配置指向正在运行的那个后端，
否则网关会把请求转发到已停止的端口。

相关目录：

- ASR Compose：`/home/yj/projects/digital-human/services/asr-svc`
- TTS Compose：`/home/yj/projects/digital-human/services/tts-svc`
- systemd 用户单元：`~/.config/systemd/user/`

## 2. 登录并检查

从开发机登录服务器：

```bash
ssh yj@192.168.5.17
```

### 2.1 一次性状态检查

```bash
echo "== systemd 服务 =="
systemctl --user --no-pager --full status dh-app.service dh-render.service \
  dh-flashhead-render.service

echo "== 数字人容器 =="
docker ps --filter 'name=dh-' \
  --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'

echo "== 健康检查 =="
for port in 18000 18080 19001 19003 19004 19005; do
  status=$(curl --silent --show-error --output /dev/null \
    --write-out '%{http_code}' --max-time 3 "http://127.0.0.1:${port}/health" || true)
  printf '%s\tHTTP %s\n' "$port" "${status:-连接失败}"
done

echo "== GPU 进程 =="
nvidia-smi
```

健康服务应返回 `HTTP 200`。端口含义如下：

```text
18000  LLM       18080  app       19001  ASR
19003  TTS       19004  render(MuseTalk)
19005  render(FlashHead)
```

`systemctl status` 在服务正常时也可能因为分页器等待输入；按 `q` 退出即可。脚本中的
`--no-pager` 通常会避免进入分页器。

### 2.2 检查端口和日志

```bash
ss -ltnp | grep -E ':(18000|18080|19001|19003|19004|19005)\b' || true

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
ss -ltn | grep -E ':(18000|18080|19001|19003|19004|19005)\b' \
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

# 3. 启动 LLM 和 render
docker start dh-llm-svc
systemctl --user start dh-render.service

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

for port in 18000 19001 19003 19004; do
  check_health "$port" || exit 1
done

# 5. 最后启动网关/编排
systemctl --user start dh-app.service
curl --fail http://127.0.0.1:18080/health
```

如果之前执行过 `disable`，希望恢复 systemd 自启时使用：

```bash
systemctl --user enable --now dh-render.service
systemctl --user enable --now dh-app.service
```

`docker compose start` 只适用于已有容器。若容器曾被 `down` 移除，应根据
[部署方案](local-server-deployment.md)中的环境变量和构建步骤执行 `docker compose up -d`，
不要在不确认模型目录、GPU 和代理配置的情况下直接重建。

## 5. 重启服务

### 5.1 重启单个服务

```bash
# app 或 render
systemctl --user restart dh-app.service
systemctl --user restart dh-render.service

# LLM
docker restart dh-llm-svc

# ASR（两个关联容器一起重启）
cd /home/yj/projects/digital-human/services/asr-svc
docker compose restart

# TTS
cd /home/yj/projects/digital-human/services/tts-svc
docker compose restart
```

重启后必须检查对应 `/health`，不要只根据进程或容器显示 `running` 判断服务已就绪。

### 5.2 重启整套服务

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
```

### GPU 显存没有释放

```bash
nvidia-smi
docker ps --filter 'name=dh-'
systemctl --user is-active dh-render.service
```

先确认仍占用显存的 PID 和服务归属。共享服务器上可能有其他用户的 GPU 任务；不要使用
`killall python`、`pkill -f python` 或重启 Docker daemon，这些操作会影响他人服务。

### 只关闭高显存服务

当前主要 GPU 服务是 LLM、render 和 TTS，可单独停止：

```bash
docker stop dh-llm-svc dh-tts-svc
systemctl --user stop dh-render.service
```

ASR 当前使用 CPU。如 app 继续运行，其相关请求会因下游不可用而失败，因此长期释放 GPU
时也建议同时停止 `dh-app.service`。
