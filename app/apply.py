"""下发编排：切档 → 取当前值 → 差异 → 写入 → 回读校验 → 切回。"""
import asyncio
import time
import uuid

from . import client, config, db, template

_last_apply: dict[str, float] = {}
DEBOUNCE_SECONDS = 5.0


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]


def _child_name(children: list, cid: str) -> str:
    for ch in children:
        if ch.get("id") == cid:
            return str(ch.get("name") or "默认")
    return "默认"


async def _apply_one(dev: dict, tpl: dict, run_id: str, dry_run: bool) -> dict:
    name = dev["name"]
    out = {"device_id": dev["id"], "name": name, "status": "ok",
           "error": "", "children": []}

    if not dev.get("has_password") and not dev.get("pass_enc"):
        out["status"] = "skipped"
        out["error"] = "尚未设置管理密码"
        db.add_audit(run_id, dev["id"], name, "", "", "skip", message=out["error"])
        return out

    if not dry_run:
        last = _last_apply.get(dev["id"], 0)
        if time.time() - last < DEBOUNCE_SECONDS:
            out["status"] = "skipped"
            out["error"] = "刚刚已下发过，请稍后再试"
            return out
        _last_apply[dev["id"]] = time.time()

    try:
        async with client.new_client() as c:
            state = await client.get_state(dev, c)
            original = str(state.get("activeChild") or "")
            children = state.get("children") or []
            db.sync_children(dev["id"], children)

            ids = [original] + [str(ch.get("id") or "") for ch in children
                                if str(ch.get("id") or "") != original]
            ids = [i for i in ids if i is not None]
            current_id = original

            try:
                for cid in ids:
                    entry = {"child_id": cid, "child_name": _child_name(children, cid),
                             "changed": [], "not_effective": [], "error": ""}
                    try:
                        if cid != current_id:
                            await client.switch_child(dev, c, cid)
                            current_id = cid
                            state = await client.get_state(dev, c)

                        cfg = state.get("config") or {}
                        known = db.baseline_map(dev["id"], cid)
                        payload: dict = {}
                        for k, v in template.diff(tpl, cfg).items():
                            h = template.canon(v)
                            prev = known.get(k)
                            if prev and prev[0] == h and prev[1] == "not_effective":
                                # 同样的值此前已确认设备不接受，不再重复写入与记账
                                entry["not_effective"].append(
                                    {"key": k, "new": v, "actual": cfg.get(k)})
                            else:
                                payload[k] = v
                        if not payload:
                            out["children"].append(entry)
                            continue

                        if dry_run:
                            for k, v in payload.items():
                                entry["changed"].append({"key": k, "old": cfg.get(k), "new": v})
                            out["children"].append(entry)
                            continue

                        try:
                            await client.put_config(dev, c, payload)
                        except client.DeviceError as e:
                            entry["error"] = str(e)
                            db.add_audit(run_id, dev["id"], name, cid,
                                         entry["child_name"], "error", message=str(e)[:300])
                            out["children"].append(entry)
                            continue

                        after = (await client.get_state(dev, c)).get("config") or {}
                        for k, v in payload.items():
                            if template.same(after.get(k), v):
                                entry["changed"].append({"key": k, "old": cfg.get(k), "new": v})
                                db.upsert_baseline(dev["id"], cid, k, template.canon(v))
                                db.add_audit(run_id, dev["id"], name, cid, entry["child_name"],
                                             "changed", k, cfg.get(k), v)
                            else:
                                entry["not_effective"].append(
                                    {"key": k, "new": v, "actual": after.get(k)})
                                db.upsert_baseline(dev["id"], cid, k,
                                                   template.canon(v), "not_effective")
                                db.add_audit(run_id, dev["id"], name, cid, entry["child_name"],
                                             "not_effective", k, cfg.get(k), v,
                                             "设备未接受该字段，可能版本不支持")
                    except client.DeviceError as e:
                        entry["error"] = str(e)
                        db.add_audit(run_id, dev["id"], name, cid,
                                     entry["child_name"], "error", message=str(e)[:300])
                    except Exception as e:  # noqa: BLE001
                        entry["error"] = f"{type(e).__name__}: {e}"
                        db.add_audit(run_id, dev["id"], name, cid,
                                     entry["child_name"], "error", message=entry["error"][:300])
                    out["children"].append(entry)
            finally:
                if current_id != original:
                    try:
                        await client.switch_child(dev, c, original)
                    except Exception:
                        db.add_audit(run_id, dev["id"], name, original, "",
                                     "error", message="下发结束后切回原档案失败")
    except client.NeedPassword as e:
        out["status"] = "skipped"
        out["error"] = str(e)
        db.add_audit(run_id, dev["id"], name, "", "", "skip", message=str(e))
        return out
    except client.AuthError as e:
        out["status"] = "failed"
        out["error"] = str(e)
        db.add_audit(run_id, dev["id"], name, "", "", "error", message=str(e))
        return out
    except Exception as e:  # noqa: BLE001
        out["status"] = "failed"
        out["error"] = f"{type(e).__name__}: {e}"
        db.add_audit(run_id, dev["id"], name, "", "", "error", message=out["error"][:300])
        return out

    changed = sum(len(x["changed"]) for x in out["children"])
    bad = sum(1 for x in out["children"] if x["error"])
    neff = sum(1 for x in out["children"] if x["not_effective"])
    if bad and not changed:
        out["status"] = "failed"
        out["error"] = out["error"] or "所有档案均写入失败"
    elif bad or neff:
        out["status"] = "partial"
    if not dry_run:
        db.update_sync_result(dev["id"], out["status"])
    return out


async def apply(device_ids: list[str], dry_run: bool = False) -> dict:
    tpl = dict(template.load())
    tpl.pop("name", None)
    run_id = new_run_id()

    devs = []
    for did in device_ids:
        d = db.get_device(did, with_secret=True)
        if d:
            devs.append(d)

    sem = asyncio.Semaphore(config.APPLY_CONCURRENCY)

    async def guarded(d):
        async with sem:
            return await _apply_one(d, tpl, run_id, dry_run)

    results = await asyncio.gather(*[guarded(d) for d in devs]) if devs else []
    return {"run_id": run_id, "dry_run": dry_run, "results": list(results)}


async def collect(device_id: str, child_id: str | None = None) -> dict:
    """从设备采集当前配置作为模板草稿（未保存，由前端确认）。"""
    dev = db.get_device(device_id, with_secret=True)
    if not dev:
        raise client.DeviceError("设备不存在", "not_found")
    async with client.new_client() as c:
        state = await client.get_state(dev, c)
        original = str(state.get("activeChild") or "")
        need_switch = bool(child_id) and child_id != original
        switched = False
        try:
            if need_switch:
                await client.switch_child(dev, c, child_id)  # type: ignore[arg-type]
                switched = True
                state = await client.get_state(dev, c)
        finally:
            if switched:
                try:
                    await client.switch_child(dev, c, original)
                except Exception:
                    pass
    cfg = state.get("config") or {}
    data = template.from_device_config(cfg)
    return {"device_id": device_id, "child_id": child_id or original, "data": data}
