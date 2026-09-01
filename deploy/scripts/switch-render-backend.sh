#!/usr/bin/env bash
# 成对切换渲染后端，避免"运行中实例"与"开机自启实例"不一致。
# 两个单元互为 Conflicts=，start 一个会自动停掉另一个，但 enable 状态不会跟着变，
# 手工操作时极易漏掉 disable，服务器重启后默认后端就与预期不符。
#
# 用法： DH_DEPLOY_HOST=user@host deploy/scripts/switch-render-backend.sh musetalk|flashhead
source "$(dirname "$0")/_common.sh"

target=${1:-}
case "$target" in
  musetalk)  unit=dh-render;            other=dh-flashhead-render; port=19004 ;;
  flashhead) unit=dh-flashhead-render;  other=dh-render;           port=19005 ;;
  *) die "用法: $0 musetalk|flashhead" ;;
esac

info "切换到 ${target}（${unit}.service）"
"${SSH[@]}" "systemctl --user disable ${other}.service 2>&1 | grep -v '^Removed' || true"
"${SSH[@]}" "systemctl --user enable --now ${unit}.service 2>&1 | grep -v '^Created' || true"

info "等待 ${port}/health 就绪（模型加载与 idle_loop 生成可能较慢）..."
if wait_health "$port" 300; then
  ok "${target} 已就绪"
else
  die "${port}/health 超时。查看日志： ssh \$DH_DEPLOY_HOST journalctl --user -u ${unit}.service -n 50"
fi

echo
"${SSH[@]}" "for u in dh-render dh-flashhead-render; do printf '%-28s %-10s %s\n' \"\$u\" \"\$(systemctl --user is-active \$u.service)\" \"\$(systemctl --user is-enabled \$u.service)\"; done"
echo
info "提醒：app 侧没有全局后端开关，实际走哪个端点由会话所选形象的 renderBackend 决定。"
info "请确认管理后台的默认形象与当前后端一致，否则新会话会连到未运行的渲染服务。"
