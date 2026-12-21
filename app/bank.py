"""NAS 总题库：存储、预检、发布为设备可拉的 JSON、同步到各终端。

设备端（StudyOnTV 0.5.19+）自带「远程题库」：每 15 分钟拉一次 URL，
只读快照，失败保留本地。这里只负责产出一个格式合法、去重过的 JSON。
"""
import asyncio
import hashlib
import json
import os
import socket
import time
import uuid

from . import client, config, db

TYPES = ("single", "multiple", "boolean", "text", "subjective")
MAX_ERRORS = 40


def lan_ip() -> str:
    """取本机在局域网里的出口地址，用来拼给设备用的题库 URL。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("223.5.5.5", 53))
            ip = s.getsockname()[0]
        finally:
            s.close()
        return "" if not ip or ip.startswith("127.") else ip
    except Exception:
        return ""


def public_url() -> str:
    host = lan_ip()
    return f"http://{host}:{config.PORT}/bank/questions.json" if host else ""


def _fp(stem: str) -> str:
    norm = " ".join((stem or "").split()).lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _norm_item(raw: dict) -> dict:
    """把一条题整理成设备端能吃的样子；不改动用户填的内容。"""
    item = dict(raw or {})
    stem = str(item.get("q") or "").strip()
    qtype = str(item.get("type") or "single").strip()
    item.pop("remoteSource", None)          # 从设备回收时剥掉来源标记，避免把远程源带进总库
    item["id"] = str(item.get("id") or ("q_" + uuid.uuid4().hex))
    item["q"] = stem
    item["type"] = qtype
    item["subject"] = str(item.get("subject") or "常识").strip() or "常识"
    item["level"] = str(item.get("level") or "").strip()
    item["tip"] = str(item.get("tip") or "")
    try:
        item["difficulty"] = max(1, min(5, int(item.get("difficulty") or 2)))
    except Exception:
        item["difficulty"] = 2
    if qtype == "boolean":
        item["a"] = ["正确", "错误"]
        item.setdefault("k", 0)
    elif qtype in ("single", "multiple"):
        opts = item.get("a")
        item["a"] = [str(x) for x in opts] if isinstance(opts, list) else []
        if qtype == "single":
            item["k"] = int(item.get("k") if item.get("k") is not None else -1)
        else:
            idx = item.get("correctIndices")
            item["correctIndices"] = [int(x) for x in idx] if isinstance(idx, list) else []
    elif qtype == "text":
        ans = item.get("answers")
        item["answers"] = [str(x) for x in ans] if isinstance(ans, list) else []
    return item


def validate(items: list[dict]) -> dict:
    """与设备端 upsertQuestion / 远程同步一致的校验，外加题干查重与体积上限。"""
    errors: list[dict] = []
    warnings: list[dict] = []
    seen: dict[str, int] = {}
    seen_ids: dict[str, int] = {}

    def add(i, stem, msg):
        if len(errors) < MAX_ERRORS:
            errors.append({"index": i, "q": (stem or "")[:40], "message": msg})

    if not items:
        add(0, "", "题库是空的，先导入或从设备拉取")
    if len(items) > config.BANK_MAX_ITEMS:
        add(0, "", f"题目超过上限 {config.BANK_MAX_ITEMS} 条")

    for i, raw in enumerate(items):
        it = _norm_item(raw)
        stem = it["q"]
        if not stem:
            add(i, "", "题干为空")
            continue
        if len(stem) > 5000:
            add(i, stem, "题干超过 5000 字")
        fp = _fp(stem)
        if fp in seen:
            add(i, stem, f"题干与第 {seen[fp] + 1} 题重复（设备端会把整批拒掉）")
        else:
            seen[fp] = i

        qid = str(it.get("id") or "")
        if qid:
            if qid in seen_ids:
                add(i, stem, f"题目 id 与第 {seen_ids[qid] + 1} 题重复（设备端按 id 生成快照键，会整批失败）")
            else:
                seen_ids[qid] = i

        qtype = it["type"]
        if qtype not in TYPES:
            add(i, stem, f"题型 {qtype} 不支持")
            continue
        if qtype in ("single", "multiple", "boolean"):
            opts = it.get("a") or []
            if not (2 <= len(opts) <= 8):
                add(i, stem, f"选项需要 2–8 个，当前 {len(opts)} 个")
            elif any(not str(x).strip() for x in opts):
                add(i, stem, "存在空选项")
            if qtype == "single":
                k = it.get("k", -1)
                if not isinstance(k, int) or not (0 <= k < len(opts)):
                    add(i, stem, "单选题没有有效的正确答案")
            elif qtype == "multiple":
                idx = it.get("correctIndices") or []
                if not idx:
                    add(i, stem, "多选题没有正确答案")
                elif any((not isinstance(x, int)) or x < 0 or x >= len(opts) for x in idx):
                    add(i, stem, "多选题答案序号超出范围")
        elif qtype == "text":
            ans = it.get("answers") or []
            if not ans or any(not str(x).strip() for x in ans):
                add(i, stem, "填空题需要至少一个非空答案")

        if not it.get("subject"):
            warnings.append({"index": i, "q": stem[:40], "message": "没有科目，发布后会归到「常识」"})

    payload = json.dumps({"version": 2, "items": [_norm_item(x) for x in items]},
                         ensure_ascii=False, separators=(",", ":"))
    size = len(payload.encode("utf-8"))
    if size > config.BANK_MAX_BYTES:
        add(0, "", f"发布文件 {size} 字节，超过设备端 4MB 上限")

    return {
        "ok": not errors,
        "count": len(items),
        "bytes": size,
        "errors": errors,
        "warnings": warnings[:MAX_ERRORS],
    }


# ---------------------------------------------------------------------------
# 存储
# ---------------------------------------------------------------------------
def _row_item(row) -> dict:
    try:
        return json.loads(row["payload"])
    except Exception:
        return {}


def count() -> int:
    with db.conn() as c:
        return int(c.execute("SELECT COUNT(*) n FROM bank_items").fetchone()["n"])


def list_items(query: str = "", subject: str = "", level: str = "",
               limit: int = 200, offset: int = 0) -> dict:
    where = ["1=1"]
    args: list = []
    if query:
        where.append("payload LIKE ?")
        args.append(f"%{query}%")
    if subject:
        where.append("json_extract(payload,'$.subject') = ?")
        args.append(subject)
    if level:
        where.append("json_extract(payload,'$.level') = ?")
        args.append(level)
    sql_where = " AND ".join(where)
    with db.conn() as c:
        total = int(c.execute(f"SELECT COUNT(*) n FROM bank_items WHERE {sql_where}", args).fetchone()["n"])
        rows = c.execute(
            f"SELECT * FROM bank_items WHERE {sql_where} ORDER BY updated_at DESC, id LIMIT ? OFFSET ?",
            args + [max(1, min(limit, 2000)), max(0, offset)]).fetchall()
    return {"total": total, "items": [_row_item(r) for r in rows]}


def all_items() -> list[dict]:
    with db.conn() as c:
        rows = c.execute("SELECT * FROM bank_items ORDER BY id").fetchall()
    return [_row_item(r) for r in rows]


def facets() -> dict:
    with db.conn() as c:
        subjects = [r["v"] for r in c.execute(
            "SELECT DISTINCT json_extract(payload,'$.subject') v FROM bank_items WHERE v IS NOT NULL AND v <> '' ORDER BY v").fetchall()]
        levels = [r["v"] for r in c.execute(
            "SELECT DISTINCT json_extract(payload,'$.level') v FROM bank_items WHERE v IS NOT NULL AND v <> '' ORDER BY v").fetchall()]
    return {"subjects": subjects, "levels": levels}


def import_items(items: list[dict], replace_existing: bool = True) -> dict:
    """按 id upsert；题干重复（不同 id）的跳过，和设备端的判重口径一致。
    id 被别的题干占用时换新 id，避免设备端按 id 生成快照键时整批失败。"""
    added = updated = duplicated = 0
    now = int(time.time())
    with db.conn() as c:
        rows = c.execute("SELECT id,fingerprint FROM bank_items").fetchall()
        by_fp = {r["fingerprint"]: r["id"] for r in rows}
        by_id = {r["id"]: r["fingerprint"] for r in rows}
        for raw in items:
            it = _norm_item(raw)
            if not it["q"]:
                continue
            fp = _fp(it["q"])
            other = by_fp.get(fp)
            if other and other != it["id"]:
                duplicated += 1
                continue
            clash = by_id.get(it["id"])
            if clash and clash != fp:
                it["id"] = "q_" + uuid.uuid4().hex
            exists = it["id"] in by_id
            c.execute(
                "INSERT INTO bank_items(id,fingerprint,payload,updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET fingerprint=excluded.fingerprint, payload=excluded.payload, updated_at=excluded.updated_at",
                (it["id"], fp, json.dumps(it, ensure_ascii=False), now))
            by_fp[fp] = it["id"]
            by_id[it["id"]] = fp
            if exists and replace_existing:
                updated += 1
            else:
                added += 1
    return {"added": added, "updated": updated, "duplicated": duplicated, "total": count()}


def delete_item(qid: str) -> bool:
    with db.conn() as c:
        cur = c.execute("DELETE FROM bank_items WHERE id=?", (qid,))
        return cur.rowcount > 0


def clear() -> int:
    with db.conn() as c:
        n = int(c.execute("SELECT COUNT(*) n FROM bank_items").fetchone()["n"])
        c.execute("DELETE FROM bank_items")
    return n


# ---------------------------------------------------------------------------
# 从设备回收
# ---------------------------------------------------------------------------
async def pull_from_device(device_id: str) -> dict:
    dev = db.get_device(device_id, with_secret=True)
    if not dev:
        raise client.DeviceError("设备不存在", "not_found")
    async with client.new_client() as c:
        items = await client.get_questions_all(dev, c, limit=config.BANK_MAX_ITEMS)
    if not items:
        return {"added": 0, "updated": 0, "duplicated": 0, "total": count(), "note": "设备上没有题目"}
    res = import_items(items)
    # 记下来源设备：这台机器本身已经有这些题，再推远程源会出现两份
    db.set_setting("bank_source_device", device_id)
    db.add_audit("", device_id, dev.get("name", ""), "", "", "bank_pull", "", "",
                 {"count": len(items)}, f"从设备回收 {len(items)} 题")
    return {**res, "pulled": len(items)}


# ---------------------------------------------------------------------------
# 发布
# ---------------------------------------------------------------------------
def last_publish() -> dict:
    with db.conn() as c:
        row = c.execute("SELECT * FROM bank_publish ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return {}
    return {"at": row["ts"], "count": row["count"], "size": row["size"], "sha256": row["sha256"], "note": row["note"] or ""}


def publish(note: str = "") -> dict:
    items = all_items()
    check = validate(items)
    if not check["ok"]:
        return {"ok": False, "check": check}

    payload = {"version": 2, "items": [_norm_item(x) for x in items]}
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    os.makedirs(config.BANK_DIR, exist_ok=True)
    tmp = config.BANK_JSON + ".tmp"
    with open(tmp, "wb") as f:
        f.write(body)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, config.BANK_JSON)

    digest = hashlib.sha256(body).hexdigest()
    with db.conn() as c:
        c.execute("INSERT INTO bank_publish(ts,count,size,sha256,note) VALUES(?,?,?,?,?)",
                  (int(time.time()), len(items), len(body), digest, note))
    db.add_audit("", "", "", "", "", "bank_publish", "", "",
                 {"count": len(items), "sha256": digest[:12]}, note or "发布总题库")
    return {"ok": True, "count": len(items), "bytes": len(body), "sha256": digest,
            "url": public_url(), "check": check, "at": int(time.time())}


def stats() -> dict:
    pub = last_publish()
    f = facets()
    return {"count": count(), "publish": pub, "url": public_url(),
            "source_name": config.BANK_SOURCE_NAME,
            "source_device": db.get_setting("bank_source_device", ""), **f}


# ---------------------------------------------------------------------------
# 同步到设备
# ---------------------------------------------------------------------------
def _merge_settings(current: dict, url: str, name: str) -> dict:
    """把 NAS 源并进设备现有配置；其它字段原样带回，避免 PUT 全量覆盖把它们清掉。"""
    sources = [s for s in (current.get("sources") or []) if str(s.get("name") or "") != name]
    sources.insert(0, {"name": name, "url": url, "enabled": True})
    body = {
        "sources": sources,
        "autoAi": bool(current.get("autoAi")),
        "minimum": int(current.get("minimum") or 30),
        "batch": int(current.get("batch") or 10),
        "masteryAttempts": int(current.get("masteryAttempts") or 5),
        "masteryAccuracy": int(current.get("masteryAccuracy") or 90),
        "topic": str(current.get("topic") or ""),
    }
    types = current.get("types") or []
    if types:
        body["types"] = types
    return body


async def sync_device(dev: dict, url: str, wait_seconds: int = 20) -> dict:
    """写入源 → 触发同步 → 轮询结果。返回该设备的最终状态。"""
    name = config.BANK_SOURCE_NAME
    try:
        async with client.new_client() as c:
            current = await client.get_bank_automation(dev, c)
            await client.put_bank_automation(dev, c, _merge_settings(current, url, name))
            await client.trigger_bank_sync(dev, c)

            status: dict = {}
            entry: dict | None = None
            deadline = time.time() + wait_seconds
            while time.time() < deadline:
                await asyncio.sleep(2)
                latest = await client.get_bank_automation(dev, c)
                status = latest.get("status") or {}
                entry = next((x for x in (status.get("sources") or [])
                              if str(x.get("name") or "") == name), None)
                if entry and not latest.get("running"):
                    break
            ok = bool(entry and entry.get("ok"))
            raw_at = int(status.get("at") or 0)
            if raw_at > 10 ** 11:          # 设备返回毫秒
                raw_at //= 1000
            result = {
                "ok": ok,
                "imported": int((entry or {}).get("imported") or 0),
                "message": str((entry or {}).get("message") or ""),
                "at": raw_at or int(time.time()),
            }
    except client.NeedPassword:
        result = {"ok": False, "imported": 0, "message": "未保存家长密码，无法写入题库源"}
    except client.AuthError as e:
        result = {"ok": False, "imported": 0, "message": str(e)}
    except client.DeviceError as e:
        result = {"ok": False, "imported": 0, "message": str(e)}
    except Exception as e:  # 网络等
        result = {"ok": False, "imported": 0, "message": f"{e.__class__.__name__}: {e}"[:160]}

    result["device_id"] = dev["id"]
    result["device"] = dev.get("name") or dev["id"]
    db.mark_bank_sync(dev["id"], result)
    db.add_audit("", dev["id"], result["device"], "", "", "bank_sync", "", "",
                 {"ok": result["ok"], "imported": result["imported"]}, result["message"])
    return result


async def sync_devices(device_ids: list[str], url: str = "", include_source: bool = False) -> dict:
    url = url or public_url()
    if not url:
        return {"ok": False, "message": "拿不到 NAS 的局域网地址，检查容器是否为 host 网络", "items": []}
    if not os.path.exists(config.BANK_JSON):
        return {"ok": False, "message": "还没有发布题库，先点「发布」", "items": []}

    source_id = db.get_setting("bank_source_device", "")
    skipped: list[dict] = []
    devs = []
    for did in device_ids:
        if did == source_id and not include_source:
            # 总库就是从这台机收上来的，再推远程源会和它本地题库重复
            skipped.append({"device_id": did, "reason": "这是总库的来源设备，已有同一批题"})
            continue
        d = db.get_device(did, with_secret=True)
        if d:
            devs.append(d)
    if not devs:
        msg = "所有选中的设备都是总库来源，已跳过" if skipped else "没有可同步的设备"
        return {"ok": False, "message": msg, "items": [], "skipped": skipped}

    sem = asyncio.Semaphore(config.APPLY_CONCURRENCY)

    async def one(dev):
        async with sem:
            return await sync_device(dev, url)

    items = await asyncio.gather(*(one(d) for d in devs))
    return {"ok": all(x["ok"] for x in items), "items": list(items), "url": url, "skipped": skipped}
