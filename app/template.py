"""模板：加载、校验（白名单 + 显式黑名单）、规范化比较、从设备采集。"""
import json
import re

import yaml

from . import config, db

TIME_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


class TemplateError(ValueError):
    pass


# 刻意保持为空：模板一开始没有任何字段，就等于"什么都不下发"。
# 以前这里预置了一套默认值（40 分钟、每天 3 轮…），结果是首次进页面看到
# "全部设备待改 11 项"，手一滑点下发就把孩子已经调好的规则冲掉了。
# 空模板的语义更安全：没采集就没内容，预览差异自然显示"无改动"。
DEFAULT_TEMPLATE = {
    "name": "全屋默认策略",
}


# ---------------------------------------------------------------------------
# 规范化比较
# ---------------------------------------------------------------------------
def norm_value(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, dict):
        return {k: norm_value(x) for k, x in v.items()}
    if isinstance(v, list):
        return [norm_value(x) for x in v]
    return v


def canon(v) -> str:
    return json.dumps(norm_value(v), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def same(a, b) -> bool:
    return canon(a) == canon(b)


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------
def _check_strlist(key: str, spec: dict, v):
    if not isinstance(v, list):
        raise TemplateError(f"{spec['label']}需要是数组")
    limit = 30 if key in ("praisePhrases", "encouragePhrases") else 50
    if len(v) > limit:
        raise TemplateError(f"{spec['label']}最多 {limit} 项")
    maxlen = int(spec.get("maxlen", 64))
    out = []
    for item in v:
        if not isinstance(item, str):
            raise TemplateError(f"{spec['label']}每项必须是字符串")
        s = item.strip()
        if not s:
            continue
        if len(s) > maxlen:
            raise TemplateError(f"{spec['label']}每项不能超过 {maxlen} 个字符")
        if s not in out:
            out.append(s)
    return out


def _check_windows(key: str, spec: dict, v):
    if not isinstance(v, list):
        raise TemplateError(f"{spec['label']}需要是数组")
    if len(v) > 50:
        raise TemplateError(f"{spec['label']}最多 50 条")
    out = []
    for i, item in enumerate(v, 1):
        if not isinstance(item, dict):
            raise TemplateError(f"{spec['label']}第 {i} 条格式不正确")
        name = str(item.get("name") or "").strip()
        start = str(item.get("start") or "").strip()
        end = str(item.get("end") or "").strip()
        if not name or len(name) > 20:
            raise TemplateError(f"{spec['label']}第 {i} 条名称需要 1–20 个字")
        if not TIME_RE.match(start) or not TIME_RE.match(end):
            raise TemplateError(f"{spec['label']}第 {i} 条需要有效的开始与结束时间（HH:MM）")
        if start == end:
            raise TemplateError(f"{spec['label']}第 {i} 条开始与结束不能相同")
        days = item.get("days") or []
        if not isinstance(days, list) or any(not isinstance(d, int) or d < 0 or d > 6 for d in days):
            raise TemplateError(f"{spec['label']}第 {i} 条星期设置不正确（0=周一 … 6=周日）")
        clean = {"name": name, "start": start, "end": end, "days": sorted(set(days))}
        mode = str(item.get("mode") or "free")
        if mode not in ("free", "counted"):
            raise TemplateError(f"{spec['label']}第 {i} 条 mode 只能是 free 或 counted")
        clean["mode"] = mode
        if mode == "counted":
            mins = item.get("dailyMinutes")
            if not isinstance(mins, int) or not 1 <= mins <= 480:
                raise TemplateError(f"{spec['label']}第 {i} 条计入限额时需 1–480 分钟")
            clean["dailyMinutes"] = mins
        out.append(clean)
    return out


def _check_week(key: str, spec: dict, v):
    if not isinstance(v, list) or len(v) != 7:
        raise TemplateError("每周时段需要正好 7 个字符串（周一到周日）")
    for i, day in enumerate(v):
        if not isinstance(day, str) or len(day) != 48 or set(day) - {"0", "1"}:
            raise TemplateError(f"每周时段第 {i + 1} 天需要 48 个 0/1 字符（每格半小时）")
    return list(v)


def _check(key: str, spec: dict, v):
    t = spec["type"]
    label = spec["label"]

    if t == "int":
        if isinstance(v, bool) or not isinstance(v, int):
            raise TemplateError(f"{label}需要是整数")
        lo, hi = spec.get("min"), spec.get("max")
        if lo is not None and not lo <= v <= (hi if hi is not None else v):
            raise TemplateError(f"{label}需要在 {lo}–{hi} 之间")
        return v

    if t == "float":
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise TemplateError(f"{label}需要是数字")
        lo, hi = spec.get("min"), spec.get("max")
        if lo is not None and not lo <= v <= (hi if hi is not None else v):
            raise TemplateError(f"{label}需要在 {lo}–{hi} 之间")
        return float(v)

    if t == "bool":
        if not isinstance(v, bool):
            raise TemplateError(f"{label}需要是 true/false")
        return v

    if t == "time":
        s = str(v).strip()
        if not TIME_RE.match(s):
            raise TemplateError(f"{label}需要是 HH:MM 格式")
        return s

    if t == "enum":
        allowed = [val for val, _ in spec["options"]]
        if v not in allowed:
            raise TemplateError(f"{label}取值不正确，可选：{'、'.join(str(a) or '默认' for a in allowed)}")
        return v

    if t == "strlist":
        return _check_strlist(key, spec, v)

    if t == "week":
        return _check_week(key, spec, v)

    if t == "json":
        kind = spec.get("kind")
        if kind == "windows":
            return _check_windows(key, spec, v)
        if not isinstance(v, dict):
            raise TemplateError(f"{label}需要是对象")
        return v

    raise TemplateError(f"{label}类型未知")


def validate(data: dict) -> dict:
    if not isinstance(data, dict):
        raise TemplateError("模板必须是一个键值对象")

    denied = [k for k in data if k in config.DENIED]
    if denied:
        detail = "；".join(f"{k}：{config.DENIED[k]}" for k in denied)
        raise TemplateError(f"这些是设备本地字段，不能统一下发 —— {detail}")

    unknown = [k for k in data if k not in config.ALLOWED and k != "name"]
    if unknown:
        raise TemplateError("未知字段（不在可下发白名单内）：" + "、".join(sorted(unknown)))

    out: dict = {}
    if "name" in data:
        name = str(data["name"]).strip()[:40] or "全屋默认策略"
        out["name"] = name
    for k, v in data.items():
        if k == "name":
            continue
        out[k] = _check(k, config.FIELDS[k], v)
    return out


# ---------------------------------------------------------------------------
# 读写
# ---------------------------------------------------------------------------
def ensure_default():
    if db.get_template() is None:
        save(DEFAULT_TEMPLATE)


def load() -> dict:
    row = db.get_template()
    if not row:
        return dict(DEFAULT_TEMPLATE)
    try:
        data = yaml.safe_load(row["yaml"]) or {}
    except Exception:
        data = dict(DEFAULT_TEMPLATE)
    if not isinstance(data, dict):
        data = dict(DEFAULT_TEMPLATE)
    return data


def dump(data: dict) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)


def save(data: dict) -> dict:
    clean = validate(data)
    name = clean.pop("name", "全屋默认策略")
    db.save_template(name, dump({"name": name, **clean}))
    return {"name": name, **clean}


def from_device_config(cfg: dict) -> dict:
    """从设备当前 config 采集：只保留白名单字段，天然排除设备本地偏好。"""
    if not isinstance(cfg, dict):
        return {}
    out = {}
    for k in config.FIELDS:
        if k in cfg:
            out[k] = cfg[k]
    return out


def diff(tpl: dict, current: dict) -> dict:
    """返回模板里有、且与设备当前值不同的字段。"""
    payload = {}
    for k, v in tpl.items():
        if k == "name":
            continue
        if k not in config.ALLOWED:
            continue
        if not same(current.get(k), v):
            payload[k] = v
    return payload
