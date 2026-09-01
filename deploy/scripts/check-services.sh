#!/usr/bin/env bash
# 一次性检查目标机上所有数字人服务的状态。只读，不改变任何东西。
# 用法： DH_DEPLOY_HOST=user@host deploy/scripts/check-services.sh
source "$(dirname "$0")/_common.sh"

info "== systemd 用户级服务 =="
"${SSH[@]}" 'for u in dh-app dh-render dh-flashhead-render; do
  printf "%-28s %-10s %s\n" "$u" "$(systemctl --user is-active $u.service 2>&1)" "$(systemctl --user is-enabled $u.service 2>&1)"
done'

echo
info "== 容器 =="
"${SSH[@]}" "docker ps --filter 'name=dh-' --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'"

echo
info "== 健康检查 =="
for entry in "${DH_PORTS[@]}"; do
  port=${entry%% *}; name=${entry#* }
  code=$("${SSH[@]}" "curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:${port}/health || true")
  printf '%-6s %-22s %s\n' "$port" "$name" "${code:-连接失败}"
done

echo
info "== 渲染后端一致性 =="
"${SSH[@]}" 'bash -s' <<'REMOTE'
active=""
for b in dh-render dh-flashhead-render; do
  [ "$(systemctl --user is-active $b.service)" = "active" ] && active="$active $b"
done
enabled=""
for b in dh-render dh-flashhead-render; do
  [ "$(systemctl --user is-enabled $b.service 2>/dev/null)" = "enabled" ] && enabled="$enabled $b"
done
echo "运行中:${active:- 无}"
echo "开机自启:${enabled:- 无}"
if [ "$(echo $active | wc -w)" -gt 1 ]; then
  echo "!! 两个渲染后端同时在运行，Conflicts= 应当阻止这种情况，请排查"
elif [ -n "$active" ] && [ -n "$enabled" ] && [ "$active" != "$enabled" ]; then
  echo "!! 运行中与开机自启的渲染后端不一致，服务器重启后默认后端会改变"
  echo "   用 deploy/scripts/switch-render-backend.sh 成对切换"
fi
REMOTE

echo
info "== GPU =="
"${SSH[@]}" 'nvidia-smi --query-gpu=index,name,memory.used,memory.total,utilization.gpu --format=csv,noheader'
