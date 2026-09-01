#!/usr/bin/env bash
# 同步代码到目标机并重启 app。默认只做干跑，确认无误后加 --apply 才真正执行。
#
# 用法：
#   DH_DEPLOY_HOST=user@host deploy/scripts/deploy.sh            # 干跑，只列出将要传输和删除的内容
#   DH_DEPLOY_HOST=user@host deploy/scripts/deploy.sh --apply    # 同步并重启 dh-app
#   DH_DEPLOY_HOST=user@host deploy/scripts/deploy.sh --apply --install-units
#   DH_DEPLOY_HOST=user@host deploy/scripts/deploy.sh --apply --restart-render
#
# --install-units 默认关闭：同步代码不应顺带改动 systemd 配置。只有改过
# deploy/systemd/*.service 时才需要，加上后会先备份目标机上的现有单元。
#
# 干跑不是形式：--delete 会删除目标机上本地没有的文件，历史上服务器仓库目录里
# 出现过 .deploy-backups/（含数据库与素材备份），必须先确认删除清单为空。
source "$(dirname "$0")/_common.sh"
cd "$(dirname "$0")/../.."

APPLY=0
RESTART_RENDER=0
INSTALL_UNITS=0
for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    --restart-render) RESTART_RENDER=1 ;;
    --install-units) INSTALL_UNITS=1 ;;
    *) die "未知参数: $arg" ;;
  esac
done

RSYNC=(rsync -az --delete --exclude-from=deploy/rsync-excludes.txt ./ "${DH_DEPLOY_HOST}:${DH_DEPLOY_DIR}/")

info "== 将被删除的目标机文件 =="
deletions=$("${RSYNC[@]}" --dry-run --out-format='%n' 2>&1 | grep -E '^deleting|cannot delete' || true)
if [ -n "$deletions" ]; then
  echo "$deletions"
  die "存在删除项，请先确认这些文件可以丢弃，或把它们加入 deploy/rsync-excludes.txt"
fi
ok "无删除项"

echo
info "== 将被同步的文件 =="
"${RSYNC[@]}" --dry-run --out-format='%n' 2>&1 | grep -vE '/$' | head -40
count=$("${RSYNC[@]}" --dry-run --out-format='%n' 2>&1 | grep -cvE '/$' || true)
echo "（共 ${count} 项）"

if [ "$APPLY" -ne 1 ]; then
  echo
  info "干跑结束。确认无误后重跑并加上 --apply。"
  exit 0
fi

echo
info "== 同步 =="
"${RSYNC[@]}"
ok "同步完成"

if [ "$INSTALL_UNITS" -eq 1 ]; then
  echo
  info "== 安装 systemd 单元 =="
  "${SSH[@]}" 'bash -s' <<'REMOTE'
set -e
ts=$(date +%Y%m%d-%H%M%S)
backup=~/.config/digital-human/unit-backups/$ts
mkdir -p "$backup"
for u in dh-app dh-render dh-flashhead-render; do
  [ -f ~/.config/systemd/user/$u.service ] && cp ~/.config/systemd/user/$u.service "$backup/"
  cp ~/projects/digital-human/deploy/systemd/$u.service ~/.config/systemd/user/$u.service
done
systemctl --user daemon-reload
echo "已备份到 $backup 并 daemon-reload"
REMOTE
  # MemoryMax 这类 cgroup 属性 daemon-reload 即生效于运行中的实例，
  # 因此改内存上限不必重启渲染服务；只有 ExecStart 变更才需要 --restart-render。
  ok "单元已更新"
fi

echo
info "== 重启 dh-app（ExecStartPre 会执行 alembic upgrade head）=="
"${SSH[@]}" 'systemctl --user daemon-reload && systemctl --user restart dh-app.service'
if wait_health 18080 60; then
  ok "app 已就绪"
else
  die "app 未在 60 秒内就绪。查看： ssh \$DH_DEPLOY_HOST journalctl --user -u dh-app.service -n 50"
fi

if [ "$RESTART_RENDER" -eq 1 ]; then
  echo
  info "== 重启当前活跃的渲染服务 =="
  unit=$("${SSH[@]}" 'for u in dh-render dh-flashhead-render; do [ "$(systemctl --user is-active $u.service)" = active ] && echo $u; done' | head -1)
  [ -n "$unit" ] || die "没有活跃的渲染服务，跳过"
  port=19004; [ "$unit" = "dh-flashhead-render" ] && port=19005
  "${SSH[@]}" "systemctl --user restart ${unit}.service"
  info "等待 ${port}/health（模型加载较慢）..."
  wait_health "$port" 300 && ok "${unit} 已就绪" || die "${unit} 未就绪"
fi

echo
ok "部署完成。建议接着跑： deploy/scripts/check-services.sh"
