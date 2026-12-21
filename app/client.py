"""设备 HTTP 适配层：登录、会话、读写配置、切换孩子档案。"""
import time

import httpx

from . import config, crypto, db


class DeviceError(Exception):
    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


class AuthError(DeviceError):
    def __init__(self, message: str = "管理密码错误", code: str = "auth_failed"):
        super().__init__(message, code)


class NeedPassword(DeviceError):
    def __init__(self, message: str = "尚未设置该设备的管理密码", code: str = "need_password"):
        super().__init__(message, code)


def base_url(dev: dict) -> str:
    return f"http://{dev['ip']}:{int(dev['port'])}"


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(config.HTTP_TIMEOUT, connect=config.HTTP_CONNECT_TIMEOUT)
    )


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _err_text(r: httpx.Response) -> str:
    try:
        j = r.json()
        return str(j.get("message") or j.get("error") or "")
    except Exception:
        return (r.text or "").strip()[:180]


async def login(dev: dict, password: str, client: httpx.AsyncClient) -> tuple[str, int]:
    r = await client.post(f"{base_url(dev)}/api/auth",
                          json={"passphrase": password, "remember": True})
    if r.status_code == 401:
        raise AuthError("管理密码错误")
    if r.status_code != 200:
        raise DeviceError(f"登录失败 HTTP {r.status_code} {_err_text(r)}", "http_error")
    j = r.json()
    return j["token"], int(j.get("expiresIn") or 43200)


async def ensure_session(dev: dict, client: httpx.AsyncClient) -> str:
    exp = int(dev.get("session_exp") or 0)
    enc = dev.get("session_enc") or ""
    if enc and exp > time.time() + config.SESSION_REFRESH_AHEAD:
        return crypto.vault.decrypt(enc)

    pass_enc = dev.get("pass_enc") or ""
    if not pass_enc:
        raise NeedPassword()
    password = crypto.vault.decrypt(pass_enc)
    token, ttl = await login(dev, password, client)
    token_enc = crypto.vault.encrypt(token)
    new_exp = int(time.time()) + ttl
    db.save_session(dev["id"], token_enc, new_exp)
    dev["session_enc"] = token_enc
    dev["session_exp"] = new_exp
    return token


async def _authed_get(dev: dict, client: httpx.AsyncClient, path: str) -> dict:
    token = await ensure_session(dev, client)
    r = await client.get(f"{base_url(dev)}{path}", headers=_h(token))
    if r.status_code == 401:
        # 会话可能已被设备重置，清掉重登一次
        db.clear_session(dev["id"])
        dev["session_enc"] = ""
        dev["session_exp"] = 0
        token = await ensure_session(dev, client)
        r = await client.get(f"{base_url(dev)}{path}", headers=_h(token))
    if r.status_code != 200:
        raise DeviceError(f"读取失败 HTTP {r.status_code} {_err_text(r)}", "read_failed")
    return r.json()


async def get_state(dev: dict, client: httpx.AsyncClient) -> dict:
    return await _authed_get(dev, client, "/api/state")


async def put_config(dev: dict, client: httpx.AsyncClient, payload: dict) -> dict:
    token = await ensure_session(dev, client)
    r = await client.put(f"{base_url(dev)}/api/config", headers=_h(token), json=payload)
    if r.status_code != 200:
        raise DeviceError(f"写入失败 HTTP {r.status_code} {_err_text(r)}", "write_failed")
    return r.json()


async def switch_child(dev: dict, client: httpx.AsyncClient, child_id: str) -> dict:
    token = await ensure_session(dev, client)
    r = await client.post(f"{base_url(dev)}/api/children/switch",
                          headers=_h(token), json={"id": child_id})
    if r.status_code != 200:
        raise DeviceError(f"切换档案失败 HTTP {r.status_code} {_err_text(r)}", "switch_failed")
    return r.json()


async def verify_and_store_password(device_id: str, password: str) -> dict:
    """先用密码真登录一次，成功才落盘，并顺手保留这条 30 天会话。"""
    dev = db.get_device(device_id, with_secret=True)
    if not dev:
        raise DeviceError("设备不存在", "not_found")
    async with new_client() as c:
        token, ttl = await login(dev, password, c)
    db.set_password(device_id, crypto.vault.encrypt(password))
    db.save_session(device_id, crypto.vault.encrypt(token), int(time.time()) + ttl)
    return db.get_device(device_id) or {}


# ---------------------------------------------------------------------------
# 远程题库（bank-automation）
# ---------------------------------------------------------------------------
async def _authed_send(dev: dict, client: httpx.AsyncClient, method: str, path: str,
                       payload: dict | None = None) -> dict:
    """带会话的通用请求；401 时清掉会话重登一次。"""
    token = await ensure_session(dev, client)
    url = f"{base_url(dev)}{path}"
    r = await client.request(method, url, headers=_h(token), json=payload)
    if r.status_code == 401:
        db.clear_session(dev["id"])
        dev["session_enc"] = ""
        dev["session_exp"] = 0
        token = await ensure_session(dev, client)
        r = await client.request(method, url, headers=_h(token), json=payload)
    if r.status_code != 200:
        raise DeviceError(f"{method} {path} 失败 HTTP {r.status_code} {_err_text(r)}", "http_error")
    return r.json()


async def get_bank_automation(dev: dict, client: httpx.AsyncClient) -> dict:
    return await _authed_send(dev, client, "GET", "/api/bank-automation")


async def put_bank_automation(dev: dict, client: httpx.AsyncClient, body: dict) -> dict:
    return await _authed_send(dev, client, "PUT", "/api/bank-automation", body)


async def trigger_bank_sync(dev: dict, client: httpx.AsyncClient) -> dict:
    return await _authed_send(dev, client, "POST", "/api/bank-automation/sync", {})


async def get_questions_all(dev: dict, client: httpx.AsyncClient, limit: int = 5000) -> list[dict]:
    data = await _authed_send(dev, client, "GET", f"/api/questions?all=1&limit={int(limit)}&sort=newest")
    return list(data.get("items") or [])
