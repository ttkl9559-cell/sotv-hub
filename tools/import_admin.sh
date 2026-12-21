#!/usr/bin/env bash
# 从自己的 StudyOnTV APK 导入家长管理界面（一次性）。
#
# 方式一（默认，通过 hub 上传，最常用）：
#   HUB=http://192.168.124.8:8098 HUB_PASSWORD=000000 bash tools/import_admin.sh app.apk
#
# 方式二（直接解到数据目录，离线/脚本用）：
#   bash tools/import_admin.sh app.apk --dir /vol7/@appdata/sotvhub/admin
#
# 导入完 /admin/ 就能打开；之后不用再传。
set -euo pipefail

APK="${1:-}"
if [ -z "$APK" ] || [ ! -f "$APK" ]; then
  echo "用法：$0 <StudyOnTV.apk> [--dir <data/admin>]" >&2
  exit 1
fi

if [ "${2:-}" = "--dir" ]; then
  OUT="${3:?--dir 后面要跟目标目录}"
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  unzip -qo "$APK" 'assets/admin/*' -d "$TMP"
  [ -f "$TMP/assets/admin/index.html" ] || { echo "APK 里没有 assets/admin/index.html" >&2; exit 1; }
  rm -rf "$OUT"
  mkdir -p "$OUT"
  cp -a "$TMP/assets/admin/." "$OUT/"
  echo "已解压到 $OUT（$(find "$OUT" -type f | wc -l) 个文件）"
  exit 0
fi

HUB="${HUB:-http://127.0.0.1:8098}"
PW="${HUB_PASSWORD:-000000}"
JAR="$(mktemp)"
trap 'rm -f "$JAR"' EXIT

code="$(curl -sS --noproxy '*' -m 15 -c "$JAR" -o /dev/null -w '%{http_code}' \
  -H 'Content-Type: application/json' \
  -d "{\"password\":\"$PW\"}" \
  "$HUB/api/login")"
[ "$code" = "200" ] || { echo "登录失败（HTTP $code）。检查 HUB 地址和 HUB_PASSWORD" >&2; exit 1; }

echo "上传 $(basename "$APK") → $HUB/api/admin/import"
curl -sS --noproxy '*' -m 180 -b "$JAR" -X POST \
  -H 'Content-Type: application/octet-stream' \
  --data-binary @"$APK" \
  "$HUB/api/admin/import"
echo
