#!/usr/bin/env bash
# 重新构建家长界面（StudyOnTV parent-ui）到运行数据目录，供本地/测试用。
# 正式部署请直接用本人设备的 APK 在 hub 里导入（/api/admin/import），不需要本脚本。
# 上游改版后想先本地看效果时用：
#    ./tools/rebuild-admin.sh ../studyontv-fork/parent-ui
set -euo pipefail

HUB_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SRC="${1:-$HUB_DIR/../studyontv-fork/parent-ui}"
OUT="${ADMIN_OUT:-$HUB_DIR/data/admin}"   # 与 config.ADMIN_DIR 一致（DATA_DIR 默认 ./data）

if [ ! -d "$SRC" ]; then
  echo "找不到 parent-ui：$SRC" >&2
  echo "用法：$0 <path-to-parent-ui>" >&2
  exit 1
fi

mkdir -p "$OUT"
cd "$SRC"
[ -d node_modules ] || npm ci
npx vite build --outDir "$OUT" --emptyOutDir

echo
echo "已生成 $OUT"
echo "复查清单："
echo "  1. 打开家长面板，左侧是否只剩「学习计划」（模板模式）"
echo "  2. 展开「更多答题与显示设置」，学习页字号/倒计时角标位置/打乱选项顺序 是否仍被隐藏"
echo "  3. 若失效，改 app/embedded.py 里的 HIDE_FIELDS / HIDE_PAGES"
