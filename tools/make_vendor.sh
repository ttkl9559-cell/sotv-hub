#!/bin/bash
# 生成两个架构的 Python 依赖目录。必须在飞牛 NAS（Debian 12 / Python 3.11）上跑。
#
#   bash tools/make_vendor.sh            # 两个架构都生成
#   bash tools/make_vendor.sh x86        # 只生成 x86_64
#   bash tools/make_vendor.sh arm        # 只生成 aarch64
#
# 产物：vendor/x86_64、vendor/aarch64，之后 build_fpk.py 直接读这两份。
# arm 那份用 pip download 跨平台下载 wheel 再解包（本机装不了 ARM 的 .so）。
set -euo pipefail

cd "$(dirname "$0")/.."
PY=${PY:-python3}
MIRROR=${MIRROR:-https://mirrors.aliyun.com/pypi/simple/}
WHICH=${1:-both}

REQ=(
  "fastapi>=0.115,<1"
  "uvicorn>=0.30"
  "httpx>=0.27"
  "PyYAML>=6.0"
  "cryptography>=42"
)

echo "== $($PY -V) / $(uname -m) =="

clean() {
  find "$1" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
  find "$1" \( -name '*.pyc' -o -name '*.pyo' \) -delete 2>/dev/null || true
  # 元数据里的哈希清单和许可文件对运行没用，能省几 MB
  find "$1" -name 'RECORD' -delete 2>/dev/null || true
}

build_x86() {
  echo "== x86_64：直接装到 vendor/x86_64 =="
  rm -rf vendor/x86_64
  mkdir -p vendor/x86_64
  "$PY" -m pip install -q --no-cache-dir --no-compile \
    --target vendor/x86_64 --index-url "$MIRROR" "${REQ[@]}"
  clean vendor/x86_64
}

build_arm() {
  echo "== aarch64：下载 wheel 后解包 =="
  rm -rf vendor/aarch64
  mkdir -p vendor/aarch64
  WHL=$(mktemp -d)
  trap 'rm -rf "$WHL"' EXIT
  "$PY" -m pip download -q --no-cache-dir --dest "$WHL" \
    --only-binary=:all: \
    --platform manylinux2014_aarch64 \
    --platform manylinux_2_17_aarch64 \
    --platform manylinux_2_28_aarch64 \
    --python-version 311 --implementation cp \
    --abi cp311 --abi abi3 --abi none \
    --index-url "$MIRROR" "${REQ[@]}"
  for w in "$WHL"/*.whl; do
    unzip -qo "$w" -d vendor/aarch64
  done
  clean vendor/aarch64
}

case "$WHICH" in
  x86)  build_x86 ;;
  arm)  build_arm ;;
  both) build_x86; build_arm ;;
  *)    echo "用法：$0 [x86|arm|both]"; exit 1 ;;
esac

echo "== 结果 =="
for d in vendor/x86_64 vendor/aarch64; do
  [ -d "$d" ] || continue
  printf '%-18s %6s  %s 个 .so\n' "$d" "$(du -sh "$d" | cut -f1)" \
    "$(find "$d" -name '*.so' | wc -l)"
done
