"""sotv-hub：局域网内 StudyOnTV 设备设置统一下发。"""
import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import apply as applier
from . import adminui, backup, bank, client, config, crypto, db, discover, template

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("sotv-hub")

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
COOKIE_NAME = "hub_session"
COOKIE_MAX_AGE = 30 * 86400

DEFAULT_PASSWORD = "000000"

# 口令哈希与代数缓存在内存里：authed() 每个请求都要调用，不能每次都读库。
_auth: dict = {"hash": "", "epoch": 1, "loaded": False}


def _hash_password(pwd: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}${dk.hex()}"


def _check_password(pwd: str) -> bool:
    stored = _auth_state()[0]
    if "$" not in stored:
        return False
    salt_hex, dk_hex = stored.split("$", 1)
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt, 120_000)
    return hmac.compare_digest(dk.hex(), dk_hex)


def _auth_state() -> tuple[str, int]:
    if not _auth["loaded"]:
        _reload_auth()
    return _auth["hash"], _auth["epoch"]


def _reload_auth() -> None:
    _auth["hash"] = db.get_setting("hub_password")
    _auth["epoch"] = int(db.get_setting("password_epoch", "1") or 1)
    _auth["loaded"] = True


def _ensure_password() -> None:
    """首次启动写入默认口令；之后一律以库里的为准（环境变量只做种子）。"""
    if db.get_setting("hub_password"):
        _reload_auth()
        return
    seed = (os.environ.get("HUB_PASSWORD") or "").strip() or DEFAULT_PASSWORD
    db.set_setting("hub_password", _hash_password(seed))
    db.set_setting("password_epoch", "1")
    _reload_auth()
    if seed == DEFAULT_PASSWORD:
        log.warning("当前使用默认口令 %s，请在页面上尽快修改", DEFAULT_PASSWORD)

# ---------------------------------------------------------------------------
# 认证
# ---------------------------------------------------------------------------
_fail: dict[str, list] = {}
MAX_FAIL = 5
LOCK_SECONDS = 300


def _sign(exp: int) -> str:
    """票据格式 exp.epoch.mac —— epoch 跟着口令走，改口令即全端掉线。"""
    epoch = _auth_state()[1]
    msg = f"{exp}:{epoch}".encode("ascii")
    mac = hmac.new(crypto.vault.raw, msg, hashlib.sha256).hexdigest()
    return f"{exp}.{epoch}.{mac}"


def _verify(value: str | None) -> bool:
    if not value or value.count(".") != 2:
        return False
    exp_s, epoch_s, sig = value.split(".", 2)
    try:
        exp = int(exp_s)
        epoch = int(epoch_s)
    except ValueError:
        return False
    if exp < time.time():
        return False
    if epoch != _auth_state()[1]:
        return False
    msg = f"{exp}:{epoch}".encode("ascii")
    expect = hmac.new(crypto.vault.raw, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expect)


def authed(request: Request) -> bool:
    return _verify(request.cookies.get(COOKIE_NAME))


def require_auth(request: Request):
    if not authed(request):
        raise HTTPException(status_code=401, detail="未登录")
    return True


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    template.ensure_default()
    _ensure_password()
    log.info("数据目录 %s，监听端口 %s，局域网前缀 %s",
             config.DATA_DIR, config.PORT, discover.guess_subnet() or "（未探测到）")
    if bank.public_url():
        log.info("题库发布地址 %s", bank.public_url())
    task = asyncio.create_task(backup.loop())
    task_ui = asyncio.create_task(adminui.loop())
    try:
        yield
    finally:
        task.cancel()
    task_ui.cancel()


app = FastAPI(title="sotv-hub", version=config.VERSION, docs_url=None, redoc_url=None,
              lifespan=lifespan)

# ---------------------------------------------------------------------------
# 模型
# ---------------------------------------------------------------------------
class LoginBody(BaseModel):
    password: str


class PasswordBody(BaseModel):
    password: str


class ChangePwdBody(BaseModel):
    old: str
    new: str = Field(min_length=4, max_length=64)


class DevicePatch(BaseModel):
    auto_apply: bool | None = None
    note: str | None = None


class TemplateBody(BaseModel):
    data: dict


class CollectBody(BaseModel):
    device_id: str
    child_id: str | None = None


class ApplyBody(BaseModel):
    device_ids: list[str] = Field(default_factory=list)
    dry_run: bool = False


# ---------------------------------------------------------------------------
# 认证接口
# ---------------------------------------------------------------------------
@app.get("/api/me")
def me(request: Request):
    return {
        "authed": authed(request),
        "version": config.VERSION,
        "subnet": discover.guess_subnet(),
        "default_password": _check_password(DEFAULT_PASSWORD),
    }


@app.post("/api/login")
def login(body: LoginBody, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    rec = _fail.setdefault(ip, [0, 0.0])
    if rec[1] > time.time():
        raise HTTPException(status_code=429, detail=f"尝试过多，请 {int(rec[1] - time.time())} 秒后再试")
    if not _check_password(body.password):
        rec[0] += 1
        if rec[0] >= MAX_FAIL:
            rec[0] = 0
            rec[1] = time.time() + LOCK_SECONDS
            raise HTTPException(status_code=429, detail="尝试过多，已锁定 5 分钟")
        raise HTTPException(status_code=401, detail="口令错误")
    rec[0] = 0
    rec[1] = 0.0
    response.set_cookie(COOKIE_NAME, _sign(int(time.time()) + COOKIE_MAX_AGE),
                        max_age=COOKIE_MAX_AGE, httponly=True, samesite="strict")
    return {"ok": True, "default_password": _check_password(DEFAULT_PASSWORD)}


@app.post("/api/password")
def change_password(body: ChangePwdBody, request: Request, response: Response):
    require_auth(request)
    if not _check_password(body.old):
        raise HTTPException(status_code=400, detail="原口令不正确")
    if body.new == body.old:
        raise HTTPException(status_code=400, detail="新口令与原口令相同")
    db.set_setting("hub_password", _hash_password(body.new))
    # epoch +1：其它浏览器上的旧票立刻失效
    db.set_setting("password_epoch", str(_auth_state()[1] + 1))
    _reload_auth()
    response.set_cookie(COOKIE_NAME, _sign(int(time.time()) + COOKIE_MAX_AGE),
                        max_age=COOKIE_MAX_AGE, httponly=True, samesite="strict")
    return {"ok": True, "kicked_others": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


# ---------------------------------------------------------------------------
# 设备
# ---------------------------------------------------------------------------
@app.get("/api/devices")
def devices(_: bool = Depends(require_auth)):
    return {"items": db.list_devices()}


@app.post("/api/scan")
async def scan(_: bool = Depends(require_auth)):
    found, subnet = await discover.discover()
    n = db.upsert_found(found)
    log.info("扫描完成 subnet=%s 发现 %s 台", subnet or "-", n)
    return {"found": n, "subnet": subnet, "items": db.list_devices()}


@app.post("/api/devices/{device_id}/password")
async def set_password(device_id: str, body: PasswordBody, _: bool = Depends(require_auth)):
    try:
        dev = await client.verify_and_store_password(device_id, body.password)
    except client.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except client.DeviceError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "device": dev}


@app.patch("/api/devices/{device_id}")
def patch_device(device_id: str, body: DevicePatch, _: bool = Depends(require_auth)):
    if not db.get_device(device_id):
        raise HTTPException(status_code=404, detail="设备不存在")
    if body.auto_apply is not None:
        db.set_auto_apply(device_id, body.auto_apply)
    return {"ok": True}


@app.delete("/api/devices/{device_id}")
def remove_device(device_id: str, _: bool = Depends(require_auth)):
    db.delete_device(device_id)
    return {"ok": True}


@app.get("/api/devices/{device_id}/config")
async def device_config(device_id: str, _: bool = Depends(require_auth)):
    dev = db.get_device(device_id, with_secret=True)
    if not dev:
        raise HTTPException(status_code=404, detail="设备不存在")
    try:
        async with client.new_client() as c:
            state = await client.get_state(dev, c)
    except client.NeedPassword as e:
        raise HTTPException(status_code=400, detail=str(e))
    except client.DeviceError as e:
        raise HTTPException(status_code=502, detail=str(e))
    cfg = state.get("config") or {}
    db.sync_children(device_id, state.get("children") or [])
    return {
        "children": state.get("children") or [],
        "active": state.get("activeChild"),
        "config": template.from_device_config(cfg),
        "field_count": len(cfg),
    }


# ---------------------------------------------------------------------------
# 模板
# ---------------------------------------------------------------------------
def _schema() -> dict:
    groups = []
    for gid, gname in config.GROUPS:
        fields = []
        for key, spec in config.FIELDS.items():
            if spec["group"] != gid:
                continue
            item = {
                "key": key,
                "label": spec["label"],
                "type": spec["type"],
                "help": spec.get("help", ""),
            }
            if "min" in spec:
                item["min"] = spec["min"]
            if "max" in spec:
                item["max"] = spec["max"]
            if "maxlen" in spec:
                item["maxlen"] = spec["maxlen"]
            if "options" in spec:
                item["options"] = [{"value": v, "label": lb or str(v)} for v, lb in spec["options"]]
            if "kind" in spec:
                item["kind"] = spec["kind"]
            fields.append(item)
        groups.append({"id": gid, "name": gname, "fields": fields})
    return {"groups": groups, "denied": config.DENIED}


@app.get("/api/template")
def get_template(_: bool = Depends(require_auth)):
    data = template.load()
    return {"data": data, "yaml": template.dump(data), "schema": _schema()}


@app.put("/api/template")
def put_template(body: TemplateBody, _: bool = Depends(require_auth)):
    try:
        saved = template.save(body.data)
    except template.TemplateError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "data": saved, "yaml": template.dump(saved)}


@app.post("/api/template/collect")
async def collect_template(body: CollectBody, _: bool = Depends(require_auth)):
    try:
        res = await applier.collect(body.device_id, body.child_id)
    except client.NeedPassword as e:
        raise HTTPException(status_code=400, detail=str(e))
    except client.DeviceError as e:
        raise HTTPException(status_code=502, detail=str(e))
    data = res["data"]
    data["name"] = template.load().get("name", "全屋默认策略")
    return {"ok": True, "data": data, "child_id": res["child_id"]}


# ---------------------------------------------------------------------------
# 下发
# ---------------------------------------------------------------------------
@app.post("/api/apply")
async def do_apply(body: ApplyBody, _: bool = Depends(require_auth)):
    ids = body.device_ids or [d["id"] for d in db.list_devices() if d["auto_apply"]]
    if not ids:
        raise HTTPException(status_code=400, detail="没有可下发的设备")
    res = await applier.apply(ids, dry_run=body.dry_run)
    return res


@app.get("/api/audit")
def audit(limit: int = Query(200, ge=1, le=2000),
          device_id: str = "", run_id: str = "",
          _: bool = Depends(require_auth)):
    return {"items": db.query_audit(limit, device_id, run_id)}


# ---------------------------------------------------------------------------
# 题库（NAS 总库 → 设备自拉）
# ---------------------------------------------------------------------------
class BankImportBody(BaseModel):
    items: list[dict] = Field(default_factory=list)
    note: str = ""


class BankPullBody(BaseModel):
    device_id: str


class BankSyncBody(BaseModel):
    device_ids: list[str] = Field(default_factory=list)


class PublishBody(BaseModel):
    note: str = ""


@app.get("/bank/questions.json")
def bank_public_json():
    """设备端拉取入口：必须免鉴权（设备请求不带任何 token）。"""
    if not os.path.exists(config.BANK_JSON):
        raise HTTPException(status_code=404, detail="还没有发布题库")
    return FileResponse(config.BANK_JSON, media_type="application/json",
                        headers={"Cache-Control": "no-store"})


@app.get("/api/bank")
def bank_overview(query: str = "", subject: str = "", level: str = "",
                  limit: int = Query(200, ge=1, le=2000), offset: int = Query(0, ge=0),
                  _: bool = Depends(require_auth)):
    data = bank.list_items(query, subject, level, limit, offset)
    return {**bank.stats(), **data}


@app.post("/api/bank/import")
def bank_import(body: BankImportBody, _: bool = Depends(require_auth)):
    res = bank.import_items(body.items)
    db.add_audit("", "", "", "", "", "bank_import", "", "",
                 {"count": len(body.items)}, body.note or "导入题库")
    return res


@app.post("/api/bank/pull")
async def bank_pull(body: BankPullBody, _: bool = Depends(require_auth)):
    try:
        return await bank.pull_from_device(body.device_id)
    except client.NeedPassword as e:
        raise HTTPException(status_code=400, detail=str(e))
    except client.DeviceError as e:
        raise HTTPException(status_code=502, detail=str(e))


@app.delete("/api/bank/questions/{qid}")
def bank_delete(qid: str, _: bool = Depends(require_auth)):
    ok = bank.delete_item(qid)
    if not ok:
        raise HTTPException(status_code=404, detail="题目不存在")
    return {"ok": True}


@app.post("/api/bank/check")
def bank_check(_: bool = Depends(require_auth)):
    return bank.validate(bank.all_items())


@app.post("/api/bank/publish")
def bank_publish(body: PublishBody, _: bool = Depends(require_auth)):
    res = bank.publish(body.note)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail="预检未通过，见 check")
    return res


@app.post("/api/bank/sync")
async def bank_sync(body: BankSyncBody, _: bool = Depends(require_auth)):
    ids = body.device_ids or [d["id"] for d in db.list_devices() if d["has_password"]]
    if not ids:
        raise HTTPException(status_code=400, detail="没有可同步的设备（需要先保存家长密码）")
    return await bank.sync_devices(ids)


@app.get("/api/bank/status")
def bank_status(_: bool = Depends(require_auth)):
    items = []
    for d in db.list_devices():
        items.append({
            "id": d["id"], "name": d["name"], "online": d["online"],
            "has_password": bool(d["has_password"]),
            "at": d["bank_sync_at"], "result": d["bank_result"], "message": d["bank_message"],
        })
    return {"url": bank.public_url(),
            "source_device": db.get_setting("bank_source_device", ""),
            "items": items}


# ---------------------------------------------------------------------------
# 备份
# ---------------------------------------------------------------------------
@app.get("/api/backup")
def backup_list(_: bool = Depends(require_auth)):
    return {"dir": config.BACKUP_DIR, "items": backup.history()}


@app.post("/api/backup")
async def backup_now(_: bool = Depends(require_auth)):
    return await asyncio.to_thread(backup.run_once)


# ---------------------------------------------------------------------------
# 静态页面
# ---------------------------------------------------------------------------
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    # 必须每次都校验：静态资源靠 ?v= 版本号切换，HTML 一旦被缓存就会一直加载旧资源
    return FileResponse(os.path.join(STATIC_DIR, "index.html"),
                        headers={"Cache-Control": "no-cache"})


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})


# ---------------------------------------------------------------------------
# 内嵌家长管理界面：复用 upstream parent-ui 当模板编辑器
# ---------------------------------------------------------------------------
from . import embedded  # noqa: E402
from . import panel  # noqa: E402

embedded.register(app, authed, COOKIE_NAME, _verify)
panel.register(app, authed)
adminui.register(app, authed)
