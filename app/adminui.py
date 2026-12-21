"""家长界面的版本管理：上游检测 / 更新 / 返回上一版 / 忽略 / 版本提示。

界面来自 StudyOnTV 的 TV/Mobile APK 的 `assets/admin`，上游版本号与设备 App 同号。
但新版 UI 会调用旧设备没有的接口（实测 0.7.3 比 0.5.2 多 22 个 `/api/...`），所以：
  - 默认「设备先到位」才提示更新界面（devices_ready 闸门，前端据此分两级提示）
  - 更新前把当前版移到 `admin.prev`，随时可一键「返回上一版」
  - 回退掉的版本自动记进 ignored，避免刚退完又弹更新提示

状态文件 `data/admin_state.json`：
    {"current": {...}, "prev": {...}, "ignored": "", "latest": {...}}
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import re
import shutil
import threading
import time
import zipfile

import httpx
from fastapi import HTTPException, Request

from . import config, db, discover, embedded

log = logging.getLogger("sotv-hub.adminui")

# 蒲公英：StudyOnTV App 内置更新用的公开接口（与 App 的 Pgyer.kt 同款参数）
PGYER_CHECK = "https://www.pgyer.com/apiv1/update/check"
PGYER_SDK_KEY = "305092bc73c180b55c26012a94809131"
PGYER_TV_APPKEY = "5c78c116f305ded2cd7f34edb69a70ec"
UA = "Mozilla/5.0 (Linux; Android 5.0; StudyOnTV) AppleWebKit/537.36 StudyOnTV-Updater"

# GitHub：指定版本（tag）的 release 里有 TV APK；parent-v* 是家长端 App（不含 admin），要跳过
GITHUB_RELEASES = "https://api.github.com/repos/chadyi/StudyOnTV/releases?per_page=30"
_RELEASE_TAG = re.compile(r"^v\d+\.\d+")

CHECK_INTERVAL = 6 * 3600          # 每 6 小时查一次
STARTUP_DELAY = 60                 # 启动后 1 分钟先查一次
MAX_DOWNLOAD = 80 * 1024 * 1024

_state_lock = threading.Lock()
_update_lock: asyncio.Lock | None = None


def _vt(v) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:3])


def _read_state() -> dict:
    try:
        with open(config.ADMIN_STATE, encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}


def _save_state(st: dict) -> None:
    os.makedirs(os.path.dirname(config.ADMIN_STATE), exist_ok=True)
    tmp = config.ADMIN_STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, config.ADMIN_STATE)


def version_from_apk(data: bytes) -> str:
    """从 APK 的 AndroidManifest.xml（二进制 AXML）粗提 versionName。

    实测 StudyOnTV 的 manifest 串池是 UTF-16LE，三级版本号只出现一次（0.7.3）。
    取出现最多的 `x.y.z`；找不到返回 ""（不影响导入，只是版本显示 unknown）。
    """
    try:
        raw = zipfile.ZipFile(io.BytesIO(data)).read("AndroidManifest.xml")
    except Exception:
        return ""
    for enc in ("utf-16-le", "utf-8"):
        hits = re.findall(r"\d+\.\d+\.\d+", raw.decode(enc, "ignore"))
        if hits:
            return max(set(hits), key=hits.count)
    return ""


# --------------------------------------------------------------------------- 上游查询
async def _pgyer_latest() -> dict | None:
    form = {"_api_key": PGYER_SDK_KEY, "agKey": PGYER_TV_APPKEY,
            "version": "0.0.0", "build": "0", "sdkapi": "34"}
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(PGYER_CHECK, data=form,
                         headers={"User-Agent": UA, "Accept": "application/json"})
    if r.status_code != 200:
        return None
    j = r.json()
    d = j.get("data") or {}
    ver = str(d.get("version") or "").strip()
    if j.get("code") != 0 or not ver:
        return None
    return {"version": ver, "build": int(d.get("build") or 0), "source": "pgyer",
            "notes": str(d.get("releaseNote") or "")[:300],
            "download": str(d.get("downloadURL") or "")}


async def _github_latest() -> dict | None:
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get(GITHUB_RELEASES,
                        headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    if r.status_code != 200:
        return None
    for rel in r.json():
        tag = str(rel.get("tag_name") or "")
        if not _RELEASE_TAG.match(tag):
            continue
        asset = None
        for a in rel.get("assets") or []:
            nm = str(a.get("name") or "")
            if nm.startswith("StudyOnTV-Android-TV-") and "LocalOnly" not in nm and "EU" not in nm:
                asset = a
                break
        if not asset:
            continue
        return {"version": tag.lstrip("v"), "build": 0, "source": "github",
                "notes": str(rel.get("body") or "")[:300],
                "download": str(asset.get("browser_download_url") or "")}
    return None


async def check_latest() -> dict | None:
    """pgyer → GitHub 依次试，成功就写进 state.latest。"""
    got = None
    for fn in (_pgyer_latest, _github_latest):
        try:
            got = await fn()
        except Exception as exc:                                   # noqa: BLE001
            log.info("上游版本检查失败（%s）：%s", fn.__name__, exc)
            got = None
        if got:
            break
    if not got:
        return None
    got["checked_at"] = int(time.time())
    with _state_lock:
        st = _read_state()
        st["latest"] = got
        _save_state(st)
    return got


# --------------------------------------------------------------------------- 更新 / 回退
async def _download(url: str) -> bytes:
    async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10), follow_redirects=True) as c:
        r = await c.get(url, headers={"User-Agent": UA, "Accept": "*/*"})
    if r.status_code != 200:
        raise RuntimeError(f"下载失败 HTTP {r.status_code}")
    data = r.content
    if len(data) < 500_000 or len(data) > MAX_DOWNLOAD:
        raise RuntimeError(f"下载大小异常（{len(data)} 字节）")
    if data[:2] != b"PK":
        raise RuntimeError("下载到的不是 APK/ZIP")
    return data


def install_bytes(data: bytes, *, version: str = "", build: int = 0, source: str = "manual") -> dict:
    """写入一版界面（旧版由 import_apk 移进 admin.prev），并更新状态。"""
    ver = (version or version_from_apk(data)).strip()
    with _state_lock:
        old_cur = _read_state().get("current") or None
    res = embedded.import_apk(data)               # 内含 current → admin.prev
    meta = {"version": ver, "build": int(build or 0), "source": source,
            "at": int(time.time()), "sha256": hashlib.sha256(data).hexdigest()[:16]}
    with _state_lock:
        st = _read_state()
        st["prev"] = old_cur
        st["current"] = meta
        if ver and st.get("ignored") == ver:
            st["ignored"] = ""
        _save_state(st)
    return {"ok": True, "installed": meta, **res}


async def do_update() -> dict:
    global _update_lock
    if _update_lock is None:
        _update_lock = asyncio.Lock()
    async with _update_lock:
        cur = (_read_state().get("current") or {})
        latest = await check_latest()
        if not latest:
            latest = (_read_state().get("latest") or {})
        if not latest.get("download"):
            raise HTTPException(502, "查不到上游新版（pgyer / GitHub 都不通）")
        if cur.get("version") and _vt(latest.get("version")) <= _vt(cur.get("version")):
            raise HTTPException(400, f"当前已是 v{cur['version']}，无需更新")
        try:
            data = await _download(latest["download"])
        except HTTPException:
            raise
        except Exception as exc:                                   # noqa: BLE001
            raise HTTPException(502, f"下载新版失败：{exc}") from exc
        return install_bytes(data, version=str(latest.get("version") or ""),
                             build=int(latest.get("build") or 0),
                             source=str(latest.get("source") or ""))


def _swap_dirs(a: str, b: str) -> None:
    tmp = a + ".swap"
    shutil.rmtree(tmp, ignore_errors=True)
    os.replace(a, tmp)
    os.replace(b, a)
    os.replace(tmp, b)


def rollback() -> dict:
    """把 admin.prev 换回 admin。被退回的版本记进 ignored，防立刻又提示。"""
    if not os.path.isdir(config.ADMIN_PREV_DIR):
        raise HTTPException(400, "没有可返回的上一版")
    with _state_lock:
        st = _read_state()
        cur = st.get("current") or {}
        prev = st.get("prev") or {}
        with embedded._import_lock:
            if os.path.isdir(config.ADMIN_DIR):
                _swap_dirs(config.ADMIN_DIR, config.ADMIN_PREV_DIR)
            else:
                os.replace(config.ADMIN_PREV_DIR, config.ADMIN_DIR)
        st["current"] = prev or None
        st["prev"] = cur or None
        if cur.get("version"):
            st["ignored"] = str(cur["version"])
        _save_state(st)
    return status()


# --------------------------------------------------------------------------- 设备版本
async def refresh_devices() -> None:
    """探一次各设备的 /api/hello，更新 DB 里的 version（只影响版本提示，不动在线状态）。"""
    devs = db.list_devices()
    if not devs:
        return

    async def probe(d):
        try:
            return await discover._probe(d["ip"], int(d.get("port") or config.DEVICE_PORT), 1.2)
        except Exception:
            return None

    res = await asyncio.gather(*(probe(d) for d in devs))
    for d, h in zip(devs, res):
        if not h:
            continue
        ver = str(h.get("version") or "").strip()
        if ver and (ver != (d.get("version") or "") or h.get("questions") != d.get("questions")):
            db.set_device_hello(d["id"], version=ver, questions=h.get("questions"))


# --------------------------------------------------------------------------- 状态
def status() -> dict:
    st = _read_state()
    cur = st.get("current") or {}
    prev = st.get("prev") or {}
    latest = st.get("latest") or {}
    devs = db.list_devices()

    cur_v, latest_v = _vt(cur.get("version")), _vt(latest.get("version"))
    outdated, ahead = [], []
    for d in devs:
        dv = _vt(d.get("version"))
        item = {"id": d["id"], "name": d["name"], "version": d.get("version") or ""}
        if latest_v and dv < latest_v:
            outdated.append(item)
        if cur_v and dv < cur_v:
            ahead.append(item)

    update_available = bool(latest_v) and latest_v > cur_v \
        and st.get("ignored") != latest.get("version")
    return {
        "has_admin": embedded.has_admin(),
        "current": cur or None,
        "prev": prev or None,
        "prev_available": os.path.isdir(config.ADMIN_PREV_DIR),
        "latest": latest or None,
        "ignored": st.get("ignored", ""),
        "update_available": update_available,
        "devices_ready": not outdated,
        "devices_outdated": outdated,
        "ui_ahead_of_device": ahead,
        "now": int(time.time()),
    }


# --------------------------------------------------------------------------- 定时
async def loop() -> None:
    await asyncio.sleep(STARTUP_DELAY)
    while True:
        try:
            before = str((_read_state().get("latest") or {}).get("version") or "")
            got = await check_latest()
            await refresh_devices()
            if got and got.get("version") != before:
                log.info("家长界面上游新版 v%s（来源 %s）", got["version"], got.get("source"))
        except Exception as exc:                                   # noqa: BLE001
            log.warning("家长界面版本检查失败：%s", exc)
        await asyncio.sleep(CHECK_INTERVAL)


# --------------------------------------------------------------------------- 路由
def register(app, authed) -> None:
    def _auth(request: Request):
        if not authed(request):
            raise HTTPException(401, "未登录 sotv-hub")

    @app.get("/api/admin/status")
    def api_status(request: Request):
        _auth(request)
        return status()

    @app.post("/api/admin/check")
    async def api_check(request: Request):
        _auth(request)
        await check_latest()
        await refresh_devices()
        return status()

    @app.post("/api/admin/update")
    async def api_update(request: Request):
        _auth(request)
        return await do_update()

    @app.post("/api/admin/rollback")
    def api_rollback(request: Request):
        _auth(request)
        return rollback()

    @app.post("/api/admin/ignore")
    def api_ignore(request: Request, body: dict | None = None):
        _auth(request)
        ver = str((body or {}).get("version") or "")
        with _state_lock:
            st = _read_state()
            st["ignored"] = ver
            _save_state(st)
        return status()

    @app.post("/api/admin/import")
    async def api_import(request: Request):
        _auth(request)
        body = await request.body()
        if not body:
            raise HTTPException(400, "请求体为空（需要 APK 文件内容）")
        if len(body) > embedded.MAX_APK_BYTES:
            raise HTTPException(413, "文件太大（上限 300MB）")
        try:
            res = install_bytes(body, source="manual")
        except embedded.AdminImportError as ex:
            raise HTTPException(400, str(ex)) from ex
        meta = res["installed"]
        db.add_audit("", "", "", "", "", "admin_import", "", "",
                     {"files": res["files"], "bytes": res["bytes"], "version": meta["version"]},
                     f"导入家长管理界面 v{meta['version'] or '?'}")
        return res
