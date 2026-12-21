"""模拟一台 StudyOnTV 设备，用于没有真机时端到端验证 sotv-hub。

启动：python tests/mock_device.py [port]
刻意行为：
  - 两个档案（默认「小明」+ 带 PIN 的「小红」），config 按档案分开存
  - newFirst 字段「不支持」：静默丢弃，模拟老版本，用来验证回读校验
  - /api/bank-automation 对齐 BankAutomation.kt：快照、按题干判重、失败整批不导入
"""
import json
import sys
import time
import urllib.request

from fastapi import FastAPI, Header, HTTPException

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8099

DEVICE_ID = "mock-tv-0001"
PASSWORD = "mgr123"
TOKEN = "mock-session-token-0001"
UNSUPPORTED = {"newFirst"}

BLANK = {
    "dailyMinutes": 40, "dailyFreeMinutes": 0, "sessionMinutes": 10,
    "questionsPerRound": 5, "roundsPerDay": 3, "passRatio": 0.6,
    "allDay": True, "windowStart": "18:30", "windowEnd": "20:00",
    "weekSlots": ["0" * 48] * 7,
    "holidayMode": "sunday", "timezone": "",
    "supervisionEnabled": True, "dailyLimitEnabled": True, "roundsLimitEnabled": True,
    "restEnabled": False, "restWatchMinutes": 40, "restMinutes": 10,
    "scheduleMode": "allow", "blockSettingsDuringControl": True, "allowQuizUnlock": False,
    "playMode": "round", "coverageFirst": True, "newFirst": False,
    "spacedRepetitionEnabled": False, "spacedScope": "all", "memorizeFirst": False,
    "difficultyRewardEnabled": False, "autoNextSeconds": 0, "wrongReviewSeconds": 0,
    "praisePhrases": ["太棒了！"], "encouragePhrases": ["没关系"],
    "learningContent": "quiz", "educationalVideos": [], "videoMinutes": 1,
    "quizBanks": [], "quizSubjects": [], "quizLevels": [],
    "theme": "dark", "fontScale": 100, "countdownPosition": "top-right",
}

CONFIGS = {
    "": dict(BLANK),
    "kid-2": {**dict(BLANK), "dailyMinutes": 20, "theme": "system", "fontScale": 90},
}
CHILDREN = [
    {"id": "", "name": "小明", "createdAt": 1, "active": True, "hasPin": False},
    {"id": "kid-2", "name": "小红", "createdAt": 2, "active": False, "hasPin": True},
]
STATE = {"active": ""}

# ---------------------------------------------------------------------------
# 远程题库
# ---------------------------------------------------------------------------
BANK = {"sources": [], "autoAi": False, "minimum": 30, "batch": 10,
        "masteryAttempts": 5, "masteryAccuracy": 90, "topic": "", "types": ["single", "text"]}
BANK_STATUS: dict = {}
QUESTIONS = [
    {"id": "q_local_1", "q": "1 + 1 = ?", "a": ["1", "2", "3"], "k": 1,
     "type": "single", "subject": "数学", "level": "一年级", "difficulty": 1},
    {"id": "q_local_2", "q": "「春眠不觉晓」的下一句是？", "a": ["处处闻啼鸟", "夜来风雨声"],
     "k": 0, "type": "single", "subject": "语文", "level": "三年级", "difficulty": 2},
]

app = FastAPI()


def _check(authorization: str | None):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="unauthorized")
    if authorization[7:] != TOKEN:
        raise HTTPException(status_code=401, detail="unauthorized")


@app.get("/api/hello")
def hello():
    return {"app": "StudyOnTV", "id": DEVICE_ID, "name": "模拟电视",
            "ip": "127.0.0.1", "port": PORT, "isTv": True, "questions": len(QUESTIONS),
            "needsToken": True, "passwordRequired": True}


@app.post("/api/auth")
def login(body: dict):
    if body.get("passphrase") != PASSWORD:
        raise HTTPException(status_code=401, detail="管理密码错误")
    return {"token": TOKEN, "expiresIn": 2592000}


@app.get("/api/state")
def state(authorization: str | None = Header(None)):
    _check(authorization)
    active = STATE["active"]
    for c in CHILDREN:
        c["active"] = c["id"] == active
    cfg = CONFIGS[active]
    return {"config": dict(cfg), "children": CHILDREN, "activeChild": active,
            "learning": {"usedMinutes": 12,
                         "todayLimitMinutes": int(cfg.get("dailyMinutes") or 40),
                         "remainingSeconds": 0, "freeQuotaSeconds": 0,
                         "bootFreeSeconds": 0, "free": False, "reason": "",
                         "locked": False},
            "questions": {"total": len(QUESTIONS), "banks": []},
            "now": 0}


# --- 以下是真机有、而「嵌入式家长后台」启动时会调的接口，缺一个界面就停在「正在连接设备…」
@app.get("/api/device")
def device(authorization: str | None = Header(None)):
    _check(authorization)
    return {"id": DEVICE_ID, "name": "模拟电视", "version": "0.5.19",
            "model": "MockTV", "localOnly": False}


@app.get("/api/children")
def children(authorization: str | None = Header(None)):
    _check(authorization)
    return {"items": CHILDREN, "active": STATE["active"]}


@app.get("/api/questions/meta")
def q_meta(authorization: str | None = Header(None)):
    _check(authorization)
    return {"subjects": ["数学", "语文"], "levels": ["一年级", "三年级"], "banks": []}


@app.get("/api/reviews")
def reviews(authorization: str | None = Header(None)):
    _check(authorization)
    return {"items": [], "total": 0}


@app.get("/api/history")
def history(days: int = 7, authorization: str | None = Header(None)):
    _check(authorization)
    return {"days": [], "total": 0}


@app.get("/api/speech")
def speech(authorization: str | None = Header(None)):
    _check(authorization)
    return {"mode": "system", "autoRead": False, "engines": []}


@app.get("/api/update")
def update(authorization: str | None = Header(None)):
    _check(authorization)
    return {"checking": False, "hasUpdate": False, "latest": "", "current": "0.5.19"}


@app.post("/api/update/check")
def update_check(authorization: str | None = Header(None)):
    _check(authorization)
    return {"checking": False, "hasUpdate": False}


@app.get("/api/logs")
def logs(authorization: str | None = Header(None)):
    _check(authorization)
    return {"items": []}



@app.put("/api/config")
def put_config(body: dict, authorization: str | None = Header(None)):
    _check(authorization)
    cfg = CONFIGS[STATE["active"]]
    for k, v in body.items():
        if k in UNSUPPORTED:
            continue          # 静默丢弃：模拟设备不认识的字段
        cfg[k] = v
    return {"config": dict(cfg)}


@app.post("/api/children/switch")
def switch(body: dict, authorization: str | None = Header(None)):
    _check(authorization)
    cid = body.get("id", "")
    if cid not in CONFIGS:
        raise HTTPException(status_code=400, detail="档案不存在")
    STATE["active"] = cid
    return {"ok": True, "active": cid}


@app.get("/api/questions")
def list_questions(all: int = 0, limit: int = 500, authorization: str | None = Header(None)):
    _check(authorization)
    return {"items": QUESTIONS[:limit]}


@app.get("/api/bank-automation")
def get_bank(authorization: str | None = Header(None)):
    _check(authorization)
    return {**BANK, "running": False, "status": BANK_STATUS}


@app.put("/api/bank-automation")
def put_bank(body: dict, authorization: str | None = Header(None)):
    _check(authorization)
    srcs = body.get("sources") or []
    if len(srcs) > 20:
        raise HTTPException(status_code=400, detail="最多配置 20 个远程题库")
    names = [s.get("name") for s in srcs]
    if len(names) != len(set(names)):
        raise HTTPException(status_code=400, detail="远程题库名称需唯一")
    for s in srcs:
        u = str(s.get("url") or "")
        if not (u.startswith("http://") or u.startswith("https://")):
            raise HTTPException(status_code=400, detail="请使用 HTTP/HTTPS 地址")
    for k in ("sources", "autoAi", "minimum", "batch", "masteryAttempts",
              "masteryAccuracy", "topic", "types"):
        if k in body:
            BANK[k] = body[k]
    return {**BANK, "running": False, "status": BANK_STATUS}


def _fetch_items(url: str) -> list[dict]:
    # 显式禁用代理：本机环境里的 http_proxy 会把局域网请求转发出去
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=10) as r:
        raw = json.loads(r.read().decode("utf-8"))
    items = raw if isinstance(raw, list) else raw.get("items")
    if not items:
        raise ValueError("远程题库是空的")
    seen = set()
    for it in items:
        key = (it.get("q") or "").strip()
        if not key:
            raise ValueError("存在空题干")
        if key in seen:
            raise ValueError("远程题库存在重复 ID 或题干")
        seen.add(key)
    return items


@app.post("/api/bank-automation/sync")
def sync_bank(authorization: str | None = Header(None)):
    _check(authorization)
    results = []
    for s in BANK["sources"]:
        if not s.get("enabled", True):
            continue
        entry = {"name": s.get("name")}
        try:
            items = _fetch_items(str(s.get("url")))
            entry.update(ok=True, imported=len(items), bank="远程·" + str(s.get("name")))
        except Exception as e:
            entry.update(ok=False, imported=0, message=f"同步失败：{e}；本地题库已保留")
        results.append(entry)
    BANK_STATUS.clear()
    BANK_STATUS.update({"at": int(time.time() * 1000), "sources": results, "ok": True})
    return {"running": False, "status": BANK_STATUS}


@app.get("/debug")
def debug():
    return {"active": STATE["active"], "configs": CONFIGS,
            "bank": BANK, "bank_status": BANK_STATUS, "questions": QUESTIONS}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
