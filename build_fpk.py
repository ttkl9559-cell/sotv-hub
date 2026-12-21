# -*- coding: utf-8 -*-
"""把 sotv-hub 打成飞牛 fnOS 应用包（.fpk）。

    python build_fpk.py            # 出 x86（默认）
    python build_fpk.py arm        # 出 ARM

依赖目录要先在 NAS 上生成（见 tools/make_vendor.sh），产物落在 vendor/x86_64
或 vendor/aarch64。fpk 里不带 Docker，靠飞牛自带的 python3 跑 uvicorn。

manifest 的 platform 只能取 x86 / arm / all（arch 字段已废弃），所以两个架构是
两个独立的包，其余内容完全相同。
"""
import gzip
import hashlib
import io
import math
import os
import struct
import sys
import tarfile
import zlib

VERSION = "0.8.0"
APPNAME = "sotvhub"
PORT = 8098
ROOT = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(ROOT, "dist")

ARCH = (sys.argv[1] if len(sys.argv) > 1 else "x86").lower()
ARCHS = {
    # key -> (vendor 子目录, manifest.platform, manifest.arch, ELF e_machine)
    "x86": ("x86_64", "x86", "x86_64", 0x3E),
    "arm": ("aarch64", "arm", "aarch64", 0xB7),
}
if ARCH not in ARCHS:
    sys.exit(f"未知架构 {ARCH}，只能是 x86 或 arm")
VENDOR_ARCH, PLATFORM, MANIFEST_ARCH, ELF_MACHINE = ARCHS[ARCH]

AMP = chr(38)


# --------------------------------------------------------------------------- 图标
def _png_chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _round_rect(x, y, x0, y0, x1, y1, r):
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _near_seg(px, py, x1, y1, x2, y2, half):
    dx, dy = x2 - x1, y2 - y1
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return math.hypot(px - x1, py - y1) <= half
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / L2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy)) <= half


def make_icon(size):
    """蓝色圆角底 + 白色题卡 + 三条题行 + 右下角绿色对勾。"""
    W = H = size
    BG = (37, 99, 235)
    BG_D = (30, 64, 175)
    CARD = (255, 255, 255)
    LINE = (147, 178, 235)
    OK = (22, 163, 74)

    bg_rad = size * 0.22
    cx0, cy0, cx1, cy1 = W * 0.235, H * 0.185, W * 0.765, H * 0.735
    c_rad = size * 0.075

    okx, oky, okr = W * 0.735, H * 0.735, size * 0.140
    bar = max(1.0, size * 0.038)          # 线条粗细
    thin = max(1.0, size * 0.052)         # 对勾线宽的一半

    # (纵向相对位置, 长度比例)
    bars = ((0.30, 0.62), (0.52, 0.62), (0.74, 0.38)) if size >= 96 else ((0.34, 0.62), (0.58, 0.50))

    rows = []
    for y in range(H):
        row = bytearray([0])
        for x in range(W):
            if not _round_rect(x, y, 0, 0, W - 1, H - 1, bg_rad):
                row += bytes((0, 0, 0, 0))
                continue
            px = BG_D if (x * 0.55 + y * 0.45) > (W + H) * 0.66 else BG

            if _round_rect(x, y, cx0, cy0, cx1, cy1, c_rad):
                px = CARD
                bw = cx1 - cx0
                for frac, wfrac in bars:
                    by = cy0 + (cy1 - cy0) * frac
                    if by <= y <= by + bar and cx0 + bw * 0.11 <= x <= cx0 + bw * 0.11 + bw * wfrac:
                        px = LINE
                        break

            d = math.hypot(x - okx, y - oky)
            if d <= okr:
                px = OK
                if (_near_seg(x, y, okx - okr * 0.46, oky + okr * 0.03,
                              okx - okr * 0.12, oky + okr * 0.37, thin)
                        or _near_seg(x, y, okx - okr * 0.12, oky + okr * 0.37,
                                     okx + okr * 0.50, oky - okr * 0.33, thin)):
                    px = CARD
            row += bytes((px[0], px[1], px[2], 255))
        rows.append(bytes(row))

    ihdr = struct.pack(">IIBBBBB", W, H, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
            + _png_chunk(b"IEND", b""))


# --------------------------------------------------------------------------- 打包工具
def gz(data, level=9):
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=level, mtime=0) as g:
        g.write(data)
    return buf.getvalue()


UID, GID, UNAME = 1001, 1001, "runner"


def tar_add(tf, name, data=None, mode=0o644, isdir=False):
    if len(name) > 240:
        raise ValueError(f"路径太长，USTAR 装不下：{name}")
    ti = tarfile.TarInfo(name)
    ti.uid, ti.gid, ti.uname, ti.gname = UID, GID, UNAME, UNAME
    ti.mtime = 0
    if isdir:
        ti.type = tarfile.DIRTYPE
        ti.mode = 0o755
        ti.size = 0
        tf.addfile(ti)
    else:
        ti.mode = mode
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))


SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache"}
SKIP_EXT = {".pyc", ".pyo", ".map"}


def add_tree(tf, base, prefix, skip=()):
    """把 base 目录递归塞进 tar，prefix 是包内路径。skip 是相对 base 的目录（正斜杠）。"""
    for dirpath, dirnames, filenames in os.walk(base):
        rel = os.path.relpath(dirpath, base).replace(os.sep, "/")
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in SKIP_DIRS
            and (d if rel == "." else f"{rel}/{d}") not in skip
        )
        name = prefix if rel == "." else f"{prefix}/{rel}"
        tar_add(tf, name, isdir=True)
        for fn in sorted(filenames):
            if os.path.splitext(fn)[1].lower() in SKIP_EXT:
                continue
            full = os.path.join(dirpath, fn)
            with open(full, "rb") as f:
                data = f.read()
            mode = 0o755 if os.access(full, os.X_OK) else 0o644
            tar_add(tf, f"{name}/{fn}", data, mode)


# --------------------------------------------------------------------------- fpk 元数据
MANIFEST = (
    f"appname         = {APPNAME}\n"
    f"version         = {VERSION}\n"
    "display_name    = 题了个题管理中心\n"
    "desc            = 局域网内 StudyOnTV 设备的集中管理端：每台设备的家长后台、题库发布与同步、操作历史、自动备份\n"
    # platform 是新字段（x86/arm/all），arch 已废弃但老版本系统只认它，两个都写
    f"arch            = {MANIFEST_ARCH}\n"
    f"platform        = {PLATFORM}\n"
    "source          = thirdparty\n"
    "desktop_uidir   = ui\n"
    f"desktop_applaunchname = {APPNAME}.Application\n"
    "maintainer      = sotv-hub\n"
    "maintainer_url  = https://github.com/ttkl9559-cell/sotv-hub\n"
    "distributor     = sotv-hub\n"
    "distributor_url = https://github.com/ttkl9559-cell/sotv-hub\n"
    f"service_port    = {PORT}\n"
    # 端口由 cmd/main 自己校验（要给出「先停旧 Docker 容器」这种可操作的提示）
    "checkport       = false\n"
    "ctl_stop        = true\n"
    "install_type    = root\n"
    "checksum        = {md5}\n"
)

PRIVILEGE = '{\n    "defaults": {\n        "run-as": "root"\n    }\n}\n'

# 没有共享目录需求，但这个文件飞牛会检查存在性，缺了直接判定「不是有效的 fpk」
RESOURCE = '{\n    "data-share": {\n        "shares": []\n    }\n}\n'

UI_CONFIG = (
    '{\n'
    '    ".url": {\n'
    f'        "{APPNAME}.Application":\n'
    '        {\n'
    '            "title": "题了个题管理中心",\n'
    '            "desc": "设备家长后台 · 题库 · 历史",\n'
    '            "icon": "images/icon_{0}.png",\n'
    '            "type": "url",\n'
    f'            "port": "{PORT}",\n'
    '            "protocol": "http",\n'
    '            "url": "/",\n'
    '            "allUsers": true\n'
    '        }\n'
    '    }\n'
    '}\n')


CMD_MAIN = r'''#!/bin/bash
set -u

HERE="$(cd "$(dirname "$0")" 2>/dev/null && pwd)"
APP_ROOT="$(dirname "$HERE")"
APP_NAME="${TRIM_APPNAME:-__APPNAME__}"
PORT="${TRIM_SERVICE_PORT:-__PORT__}"
DATA_DIR="${TRIM_PKGVAR:-$APP_ROOT/var}"
TARGET="${TRIM_APPDEST:-$APP_ROOT/target}"

LOG="$DATA_DIR/hub.log"
PID_FILE="$DATA_DIR/hub.pid"
PY="/usr/bin/python3"

find_src() {
    for d in "$TARGET/server" "$APP_ROOT/target/server" "$APP_ROOT/server"; do
        [ -d "$d" ] && { echo "$d"; return 0; }
    done
    return 1
}

rotate_log() {
    [ -f "$LOG" ] || return 0
    sz=$(stat -c %s "$LOG" 2>/dev/null || echo 0)
    [ "$sz" -gt 10485760 ] && mv -f "$LOG" "$LOG.1" 2>/dev/null
    return 0
}

start() {
    mkdir -p "$DATA_DIR" 2>/dev/null
    if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
        echo "已在运行 (pid $(cat "$PID_FILE"))"; return 0
    fi
    SRC=$(find_src) || { echo "ERROR: 找不到 server 目录（$TARGET/server）"; return 1; }
    if [ ! -d "$SRC/vendor" ]; then
        echo "ERROR: 依赖目录缺失（$SRC/vendor），安装包不完整，请重新安装"; return 1
    fi
    if ss -tln 2>/dev/null | grep -q ":${PORT} "; then
        echo "ERROR: 端口 ${PORT} 已被占用。"
        echo "       如果还留着旧的 Docker 版，先执行：docker stop sotv-hub"
        return 1
    fi
    rotate_log
    cd "$SRC" || return 1
    DATA_DIR="$DATA_DIR" PORT="$PORT" TRIM_SERVICE_PORT="$PORT" \
        PYTHONPATH="$SRC/vendor" \
        nohup "$PY" -u "$SRC/run.py" >> "$LOG" 2>&1 < /dev/null &
    PID=$!
    echo "$PID" > "$PID_FILE"
    for _ in $(seq 1 20); do
        if curl -sf "http://127.0.0.1:${PORT}/api/me" >/dev/null 2>&1; then
            echo "已启动 (pid ${PID})"; return 0
        fi
        kill -0 "$PID" 2>/dev/null || { echo "ERROR: 进程已退出，看 $LOG"; return 1; }
        sleep 1
    done
    echo "已启动 (pid ${PID}，健康检查超时，看 $LOG)"
    return 0
}

stop() {
    if [ -f "$PID_FILE" ]; then
        PID=$(cat "$PID_FILE")
        kill "$PID" 2>/dev/null || true
        for _ in $(seq 1 10); do
            kill -0 "$PID" 2>/dev/null || break
            sleep 1
        done
        kill -9 "$PID" 2>/dev/null || true
        rm -f "$PID_FILE"
    fi
    SRC=$(find_src 2>/dev/null)
    if [ -n "${SRC:-}" ]; then
        pkill -f "$SRC/run.py" 2>/dev/null || true
    fi
    echo "已停止"
    return 0
}

status() {
    if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
        echo "running (pid $(cat "$PID_FILE"))"; return 0
    fi
    # 官方约定：0=运行中，3=未运行
    echo "stopped"; return 3
}

case "${1:-start}" in
    start) start ;;
    stop) stop ;;
    status) status ;;
    restart) stop; sleep 1; start ;;
    *) echo "Usage: $0 {start|stop|status|restart}"; exit 1 ;;
esac
'''.replace("__APPNAME__", APPNAME).replace("__PORT__", str(PORT))

INSTALL_INIT = '''#!/bin/bash
set -u
DATA_DIR="${TRIM_PKGVAR:-/vol1/@appdata/__APPNAME__}"
mkdir -p "$DATA_DIR" 2>/dev/null
exit 0
'''.replace("__APPNAME__", APPNAME)

INSTALL_CALLBACK = '''#!/bin/bash
set -u
APP_NAME="${TRIM_APPNAME:-__APPNAME__}"
DATA_DIR="${TRIM_PKGVAR:-/vol1/@appdata/$APP_NAME}"
mkdir -p "$DATA_DIR" 2>/dev/null
chmod 700 "$DATA_DIR" 2>/dev/null
exit 0
'''.replace("__APPNAME__", APPNAME)

UPGRADE_INIT = '''#!/bin/bash
set -u
HERE="$(cd "$(dirname "$0")" 2>/dev/null && pwd)"
"$HERE/main" stop >/dev/null 2>&1
exit 0
'''

UNINSTALL_INIT = '''#!/bin/bash
set -u
HERE="$(cd "$(dirname "$0")" 2>/dev/null && pwd)"
"$HERE/main" stop >/dev/null 2>&1
exit 0
'''

EMPTY = '#!/bin/bash\nexit 0\n'

RUN_PY = r'''#!/usr/bin/env python3
"""飞牛应用入口：先把随包的 vendor 依赖挂进 sys.path，再起 uvicorn。

不依赖 site-packages，所以飞牛系统里没装 fastapi 也能跑。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(HERE, "vendor")
for p in (VENDOR, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

PORT = int(os.environ.get("PORT") or os.environ.get("TRIM_SERVICE_PORT") or __PORT__)

try:
    import uvicorn
except Exception as exc:                                    # noqa: BLE001
    sys.stderr.write("依赖加载失败：%r\n" % (exc,))
    sys.stderr.write("vendor 目录：%s\n" % VENDOR)
    sys.stderr.write("如果飞牛升级过 Python 大版本，需要用 tools/make_vendor.sh 重新生成依赖并重打包。\n")
    raise SystemExit(1)

from app import config                                      # noqa: E402

sys.stderr.write("sotv-hub %s 端口 %s 数据 %s\n" % (config.VERSION, PORT, config.DATA_DIR))
uvicorn.run("app.main:app", host="0.0.0.0", port=PORT,
            log_level="info", access_log=False)
'''.replace("__PORT__", str(PORT))


# --------------------------------------------------------------------------- 预检
def check_vendor():
    vendor = os.path.join(ROOT, "vendor", VENDOR_ARCH)
    if not os.path.isdir(vendor):
        sys.exit(f"缺少依赖目录 vendor/{VENDOR_ARCH}\n"
                 f"先在有网的环境（NAS）上执行：bash tools/make_vendor.sh\n"
                 f"然后把 vendor/{VENDOR_ARCH} 拷回来。")
    bad, total = [], 0
    for dirpath, _, filenames in os.walk(vendor):
        for fn in filenames:
            if not fn.endswith(".so"):
                continue
            total += 1
            full = os.path.join(dirpath, fn)
            with open(full, "rb") as f:
                head = f.read(20)
            if head[:4] != b"\x7fELF":
                bad.append(f"{fn}: 不是 ELF")
                continue
            machine = struct.unpack("<H", head[18:20])[0]
            if machine != ELF_MACHINE:
                bad.append(f"{fn}: e_machine=0x{machine:02x}，应为 0x{ELF_MACHINE:02x}")
    if bad:
        sys.exit(f"vendor/{VENDOR_ARCH} 架构不匹配（目标是 {PLATFORM}）：\n  " + "\n  ".join(bad[:8]))
    size = sum(os.path.getsize(os.path.join(dp, f))
               for dp, _, fs in os.walk(vendor) for f in fs)
    print(f"依赖目录 vendor/{VENDOR_ARCH}：{total} 个 .so，{size / 1048576:.1f} MB")
    return vendor


# --------------------------------------------------------------------------- 自检
# 飞牛装机时的硬性结构，缺一项就报「不是有效的 fpk」
REQUIRED = ("app.tgz", "manifest", "ICON.PNG", "ICON_256.PNG",
            "cmd", "cmd/main", "config", "config/privilege", "config/resource")


def verify(path):
    with open(path, "rb") as f:
        raw = gzip.decompress(f.read())
    tf = tarfile.open(fileobj=io.BytesIO(raw))
    names = {m.name.rstrip("/") for m in tf.getmembers()}

    missing = [x for x in REQUIRED if x not in names]
    if missing:
        sys.exit(f"结构自检失败，缺少：{', '.join(missing)}")

    mf_raw = tf.extractfile("manifest").read()
    if b"\r" in mf_raw:
        sys.exit("结构自检失败：manifest 里有 CR，飞牛解析会出错")
    mf = {}
    for line in mf_raw.decode("utf-8").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            mf[k.strip()] = v.strip()

    app_bytes = tf.extractfile("app.tgz").read()
    if hashlib.md5(app_bytes).hexdigest() != mf.get("checksum"):
        sys.exit("结构自检失败：manifest.checksum 与 app.tgz 的 md5 不一致")

    # desktop_uidir 是相对 app/ 的，必须在 app.tgz 里真实存在
    uidir = mf.get("desktop_uidir", "ui")
    inner = tarfile.open(fileobj=io.BytesIO(gzip.decompress(app_bytes)))
    inner_names = {m.name.rstrip("/") for m in inner.getmembers()}
    if uidir not in inner_names or f"{uidir}/config" not in inner_names:
        sys.exit(f"结构自检失败：app.tgz 里没有 {uidir}/config")
    if "server/run.py" not in inner_names:
        sys.exit("结构自检失败：app.tgz 里缺 server/run.py")
    if not any(n.startswith("server/vendor/") for n in inner_names):
        sys.exit("结构自检失败：app.tgz 里没有 server/vendor 内容")
    if any("static/admin/" in n for n in inner_names):
        sys.exit("结构自检失败：app.tgz 里混进了 static/admin —— 家长界面要从 APK 导入，不能随包发布")

    # cmd 脚本必须是 LF 且可执行
    for m in tf.getmembers():
        if m.name.startswith("cmd/") and m.isfile():
            body = tf.extractfile(m).read()
            if b"\r" in body:
                sys.exit(f"结构自检失败：{m.name} 含 CRLF，bash 会报错")
            if not (m.mode & 0o111):
                sys.exit(f"结构自检失败：{m.name} 没有执行权限")
    print(f"结构自检通过：{len(names)} 个外层成员，platform={mf.get('platform')}, "
          f"arch={mf.get('arch')}, checksum 匹配")


# --------------------------------------------------------------------------- 主流程
def main():
    vendor = check_vendor()
    app_dir = os.path.join(ROOT, "app")
    if not os.path.isdir(app_dir):
        sys.exit(f"找不到应用代码目录 {app_dir}")

    # --- app.tgz：ui/（桌面入口，desktop_uidir 相对 app/）+ server/
    app_tar = io.BytesIO()
    with tarfile.open(fileobj=app_tar, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        # desktop_uidir = ui 是相对 app/ 的，所以 ui/ 必须在 app.tgz 里，
        # 只放外层飞牛读不到 → 安装时校验 desktop_uidir 失败。
        tar_add(tf, "ui", isdir=True)
        tar_add(tf, "ui/config", UI_CONFIG.encode("utf-8"))
        tar_add(tf, "ui/images", isdir=True)
        tar_add(tf, "ui/images/icon_64.png", make_icon(64))
        tar_add(tf, "ui/images/icon_128.png", make_icon(128))
        tar_add(tf, "ui/images/icon_256.png", make_icon(256))
        tar_add(tf, "server", isdir=True)
        # app/static/admin 是 StudyOnTV 的家长界面产物，不许进包（用户从自己的 APK 导入）
        add_tree(tf, app_dir, "server/app", skip=("static/admin",))
        add_tree(tf, vendor, "server/vendor")
        tar_add(tf, "server/run.py", RUN_PY.encode("utf-8"), 0o755)
    app_tgz = gz(app_tar.getvalue())
    md5 = hashlib.md5(app_tgz).hexdigest()

    # --- fpk 外壳
    fpk = io.BytesIO()
    with tarfile.open(fileobj=fpk, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        tar_add(tf, "app.tgz", app_tgz)
        tar_add(tf, "cmd", isdir=True)
        tar_add(tf, "cmd/main", CMD_MAIN.encode("utf-8"), 0o755)
        tar_add(tf, "cmd/install_init", INSTALL_INIT.encode("utf-8"), 0o755)
        tar_add(tf, "cmd/install_callback", INSTALL_CALLBACK.encode("utf-8"), 0o755)
        tar_add(tf, "cmd/upgrade_init", UPGRADE_INIT.encode("utf-8"), 0o755)
        tar_add(tf, "cmd/upgrade_callback", EMPTY.encode("utf-8"), 0o755)
        tar_add(tf, "cmd/uninstall_init", UNINSTALL_INIT.encode("utf-8"), 0o755)
        tar_add(tf, "cmd/uninstall_callback", EMPTY.encode("utf-8"), 0o755)
        tar_add(tf, "config", isdir=True)
        tar_add(tf, "config/privilege", PRIVILEGE.encode("utf-8"))
        tar_add(tf, "config/resource", RESOURCE.encode("utf-8"))
        tar_add(tf, "wizard", isdir=True)
        # 外层 ui/ 也留一份：老版本系统按 fpk 根目录找图标，新版本读 app.tgz 里的
        tar_add(tf, "ui", isdir=True)
        tar_add(tf, "ui/config", UI_CONFIG.encode("utf-8"))
        tar_add(tf, "ui/images", isdir=True)
        tar_add(tf, "ui/images/icon_64.png", make_icon(64))
        tar_add(tf, "ui/images/icon_128.png", make_icon(128))
        tar_add(tf, "ui/images/icon_256.png", make_icon(256))
        tar_add(tf, "ICON.PNG", make_icon(64))
        tar_add(tf, "ICON_256.PNG", make_icon(256))
        tar_add(tf, "manifest", MANIFEST.format(md5=md5).encode("utf-8"))

    os.makedirs(DIST, exist_ok=True)
    out = os.path.join(DIST, f"{APPNAME}_{VERSION}_{PLATFORM}.fpk")
    with open(out, "wb") as f:
        f.write(gz(fpk.getvalue()))

    print(f"已生成 {out}")
    print(f"  大小 {os.path.getsize(out) / 1048576:.1f} MB｜app.tgz {len(app_tgz) / 1048576:.1f} MB")
    print(f"  平台 {PLATFORM}｜版本 {VERSION}｜端口 {PORT}｜app.tgz md5 {md5}")
    verify(out)

    # 单独存一份图标，方便预览
    icon_dir = os.path.join(DIST, "icon")
    os.makedirs(icon_dir, exist_ok=True)
    with open(os.path.join(icon_dir, "icon_256.png"), "wb") as f:
        f.write(make_icon(256))
    with open(os.path.join(icon_dir, "icon_64.png"), "wb") as f:
        f.write(make_icon(64))


if __name__ == "__main__":
    main()
