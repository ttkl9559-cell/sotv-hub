#!/bin/bash
# 把 Docker 版 sotv-hub 的数据搬到飞牛应用目录。装好 fpk 之后用 sudo 跑一次。
#
#   sudo bash tools/migrate_data.sh                       # 默认从 /vol7/1000/Docker/sotv-hub/data
#   sudo bash tools/migrate_data.sh /path/to/old/data     # 指定源目录
#
# 会先停服务、把应用现有数据打成一个 tgz 备份，再覆盖过去，最后重新启动。
# secret.key 一起搬，所以设备密码和登录态不用重填。
set -euo pipefail

APP=sotvhub
SRC=${1:-/vol7/1000/Docker/sotv-hub/data}
VARLINK="/var/apps/$APP/var"
CMD="/var/apps/$APP/cmd/main"
PORT=8098

if [ "$(id -u)" != "0" ]; then
  echo "需要 root：sudo bash $0" >&2
  exit 1
fi
if [ ! -f "$SRC/hub.db" ]; then
  echo "源目录里没有 hub.db，确认路径：$SRC" >&2
  exit 1
fi
if [ ! -e "$VARLINK" ]; then
  echo "找不到 $VARLINK —— 先在飞牛应用中心把 $APP 装好。" >&2
  exit 1
fi

DST=$(readlink -f "$VARLINK")
echo "源：$SRC"
echo "目标：$DST"

"$CMD" stop >/dev/null 2>&1 || true

STAMP=$(date +%Y%m%d-%H%M%S)
if [ -n "$(ls -A "$DST" 2>/dev/null)" ]; then
  tar czf "$DST/pre-migrate-$STAMP.tgz" -C "$DST" . 2>/dev/null || true
  echo "原数据已备份：$DST/pre-migrate-$STAMP.tgz"
fi

cp -a "$SRC/." "$DST/"
chown -R root:root "$DST" 2>/dev/null || true
echo "数据已拷入，正在启动…"

"$CMD" start
echo "--- 自检 ---"
if curl -sf "http://127.0.0.1:$PORT/api/me" >/dev/null 2>&1; then
  curl -s "http://127.0.0.1:$PORT/api/me"; echo
  echo "打开 http://<NAS-IP>:$PORT 检查题库题数、设备列表、访问口令是否都对。"
else
  echo "服务没起来，看 $DST/hub.log" >&2
  exit 1
fi
