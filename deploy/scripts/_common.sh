# 被 deploy/scripts/ 下各脚本 source，不单独执行。
set -euo pipefail

# 目标机地址与仓库路径不写死在脚本里，避免把环境信息固化进代码；
# 本机的实际取值见 docs/guides/local-server-deployment.md。
: "${DH_DEPLOY_HOST:?请设置 DH_DEPLOY_HOST，例如 export DH_DEPLOY_HOST=user@host}"
DH_DEPLOY_DIR="${DH_DEPLOY_DIR:-/home/yj/projects/digital-human}"

SSH=(ssh -o BatchMode=yes -o ConnectTimeout=8 "$DH_DEPLOY_HOST")

# 与运维手册一致的端口清单：端口 服务名
DH_PORTS=(
  "18080 app"
  "19001 asr-svc"
  "19003 tts-svc"
  "19004 render-musetalk"
  "19005 render-flashhead"
  "${LLM_HOST_PORT:-18001} llm-svc"
)

die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }
info() { printf '\033[36m%s\033[0m\n' "$*"; }
ok() { printf '\033[32m%s\033[0m\n' "$*"; }

# 轮询单个端口的 /health，最多等待 $2 秒
wait_health() {
  local port=$1 timeout=${2:-60} waited=0
  while [ "$waited" -lt "$timeout" ]; do
    if "${SSH[@]}" "curl -sf --max-time 3 http://127.0.0.1:${port}/health >/dev/null"; then
      return 0
    fi
    sleep 2
    waited=$((waited + 2))
  done
  return 1
}
