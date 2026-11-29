#!/usr/bin/env bash
# 把本地改动同步到 NAS 并重启容器。
# 线上把 /vol1/1000/docker/raccoon-checkin-web bind 到容器的 /app，
# 所以改 Python / 前端不需要重建镜像，上传 + restart 即可生效。
#
# 用法：
#   ./deploy-nas.sh          # 上传全部源码并重启
#   ./deploy-nas.sh --dry    # 只打印将执行的动作
set -euo pipefail

CLI="${FNOS_CLI:-/root/.octop/agents/RACWC7/.octop/skills/fnos/scripts/fnos-cli}"
PROFILE="${FNOS_PROFILE:-home}"
REMOTE="${REMOTE_DIR:-/vol1/1000/docker/raccoon-checkin-web}"
CONTAINER="${CONTAINER_NAME:-raccoon-checkin}"

cd "$(dirname "$0")"

DRY=0
[[ "${1:-}" == "--dry" ]] && DRY=1

nas() {
  if [[ $DRY -eq 1 ]]; then
    echo "[dry] fnos-cli $*"
  else
    "$CLI" --profile "$PROFILE" --allow-insecure-http "$@"
  fi
}

echo "==> 上传 Python 源码到 $REMOTE"
for f in app.py core.py aes_cfb.py; do
  nas file upload "$REMOTE" "$PWD/$f" --overwrite replace --yes
done

echo "==> 上传前端到 $REMOTE/static"
nas file upload "$REMOTE/static" "$PWD/static/index.html" --overwrite replace --yes

echo "==> 重启容器 $CONTAINER"
nas docker container restart "$CONTAINER" --yes

echo "==> 完成。访问 http://nas.zx.al:8788 （重启后内存会话清空，需要重新登录面板）"
