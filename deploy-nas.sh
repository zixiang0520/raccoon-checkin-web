#!/usr/bin/env bash
# 可选：把自己维护的实例同步到飞牛 fnOS NAS（普通 Docker 用户用不到本脚本）。
#
# 线上用 bind mount 部署时，改代码不需要重建镜像，上传 + 重启容器即可：
#   容器内 /app  ←→  宿主 /vol1/1000/docker/raccoon-checkin-web
#
# 依赖：fnos-cli（飞牛 fnOS 命令行工具，见 https://github.com/zixiang0520/fnos-cli）
#
# 用法：
#   FNOS_CLI=/path/to/fnos-cli \
#   REMOTE_DIR=/vol1/1000/docker/raccoon-checkin-web \
#   ./deploy-nas.sh
#   ./deploy-nas.sh --dry     # 只打印将执行的命令
set -euo pipefail

CLI="${FNOS_CLI:-$(command -v fnos-cli 2>/dev/null || true)}"
if [[ -z "$CLI" || ! -x "$CLI" ]]; then
  echo "找不到 fnos-cli，请用 FNOS_CLI=/path/to/fnos-cli 指定" >&2
  exit 1
fi
PROFILE="${FNOS_PROFILE:-home}"
REMOTE="${REMOTE_DIR:?请设置 REMOTE_DIR，例如 /vol1/1000/docker/raccoon-checkin-web}"
CONTAINER="${CONTAINER_NAME:-raccoon-checkin}"
SITE="${SITE_URL:-http://<NAS 地址>:8788}"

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

echo "==> 完成，访问 $SITE（重启会清空内存会话，需重新登录面板）"
