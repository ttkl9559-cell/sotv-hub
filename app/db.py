"""SQLite 存储层：设备、孩子档案、模板、基线、审计。"""
import contextlib
import os
import sqlite3
import time

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
  id          TEXT PRIMARY KEY,
  name        TEXT,
  ip          TEXT NOT NULL,
  port        INTEGER NOT NULL DEFAULT 8099,
  version     TEXT,
  is_tv       INTEGER DEFAULT 0,
  questions   INTEGER DEFAULT 0,
  pass_enc    TEXT,
  session_enc TEXT,
  session_exp INTEGER DEFAULT 0,
  online      INTEGER DEFAULT 0,
  last_seen   INTEGER,
  last_sync   INTEGER,
  last_result TEXT,
  auto_apply  INTEGER DEFAULT 1,
  note        TEXT
);

CREATE TABLE IF NOT EXISTS device_children (
  device_id TEXT NOT NULL,
  child_id  TEXT NOT NULL,
  name      TEXT,
  has_pin   INTEGER DEFAULT 0,
  PRIMARY KEY (device_id, child_id)
);

CREATE TABLE IF NOT EXISTS templates (
  id         TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  yaml       TEXT NOT NULL,
  updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS settings (
  key   TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS baseline (
  device_id  TEXT NOT NULL,
  child_id   TEXT NOT NULL,
  key        TEXT NOT NULL,
  value_hash TEXT NOT NULL,
  status     TEXT DEFAULT 'ok',
  synced_at  INTEGER,
  PRIMARY KEY (device_id, child_id, key)
);

CREATE TABLE IF NOT EXISTS audit (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ts        INTEGER NOT NULL,
  run_id    TEXT,
  device_id TEXT,
  device    TEXT,
  child_id  TEXT,
  child     TEXT,
  action    TEXT,
  key       TEXT,
  old_value TEXT,
  new_value TEXT,
  message   TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts DESC);
CREATE INDEX IF NOT EXISTS idx_audit_run ON audit(run_id);

CREATE TABLE IF NOT EXISTS bank_items (
  id          TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL,
  payload     TEXT NOT NULL,
  updated_at  INTEGER
);

CREATE INDEX IF NOT EXISTS idx_bank_fp ON bank_items(fingerprint);

CREATE TABLE IF NOT EXISTS bank_publish (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  ts     INTEGER NOT NULL,
  count  INTEGER,
  size   INTEGER,
  sha256 TEXT,
  note   TEXT
);
"""


@contextlib.contextmanager
def conn():
    os.makedirs(config.DATA_DIR, exist_ok=True)
    c = sqlite3.connect(config.DB_PATH, timeout=20.0)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA busy_timeout=20000")
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def init():
    with conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        # 老库迁移：baseline.status 是后加的
        cols = [r["name"] for r in c.execute("PRAGMA table_info(baseline)").fetchall()]
        if "status" not in cols:
            c.execute("ALTER TABLE baseline ADD COLUMN status TEXT DEFAULT 'ok'")
        # 题库同步结果（0.3.0 新增）
        dcols = [r["name"] for r in c.execute("PRAGMA table_info(devices)").fetchall()]
        for name, ddl in (("bank_sync_at", "INTEGER DEFAULT 0"),
                          ("bank_result", "TEXT"),
                          ("bank_message", "TEXT")):
            if name not in dcols:
                c.execute(f"ALTER TABLE devices ADD COLUMN {name} {ddl}")


# ---------------------------------------------------------------------------
# 设备
# ---------------------------------------------------------------------------
def _device_row(row, with_secret: bool = False) -> dict:
    d = {
        "id": row["id"],
        "name": row["name"] or row["id"][:8],
        "ip": row["ip"],
        "port": row["port"],
        "version": row["version"] or "",
        "is_tv": bool(row["is_tv"]),
        "questions": row["questions"] or 0,
        "online": bool(row["online"]),
        "last_seen": row["last_seen"] or 0,
        "last_sync": row["last_sync"] or 0,
        "last_result": row["last_result"] or "",
        "auto_apply": bool(row["auto_apply"]),
        "note": row["note"] or "",
        "bank_sync_at": row["bank_sync_at"] or 0,
        "bank_result": row["bank_result"] or "",
        "bank_message": row["bank_message"] or "",
        "has_password": bool(row["pass_enc"]),
        "has_session": bool(row["session_enc"]) and (row["session_exp"] or 0) > time.time(),
    }
    if with_secret:
        d["pass_enc"] = row["pass_enc"] or ""
        d["session_enc"] = row["session_enc"] or ""
        d["session_exp"] = row["session_exp"] or 0
    return d


def list_devices() -> list[dict]:
    with conn() as c:
        rows = c.execute("SELECT * FROM devices ORDER BY is_tv DESC, name").fetchall()
    return [_device_row(r) for r in rows]


def get_device(device_id: str, with_secret: bool = False) -> dict | None:
    with conn() as c:
        row = c.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
    return _device_row(row, with_secret) if row else None


def upsert_found(items: list[dict]) -> int:
    now = int(time.time())
    seen = [i["id"] for i in items]
    with conn() as c:
        for it in items:
            c.execute(
                """INSERT INTO devices (id, name, ip, port, version, is_tv, questions, online, last_seen)
                   VALUES (?,?,?,?,?,?,?,1,?)
                   ON CONFLICT(id) DO UPDATE SET
                     name=excluded.name, ip=excluded.ip, port=excluded.port,
                     version=excluded.version, is_tv=excluded.is_tv,
                     questions=excluded.questions, online=1, last_seen=excluded.last_seen""",
                (it["id"], it.get("name", ""), it["ip"], int(it.get("port", config.DEVICE_PORT)),
                 it.get("version", ""), 1 if it.get("isTv") else 0,
                 int(it.get("questions", 0)), now),
            )
        if seen:
            marks = ",".join("?" * len(seen))
            c.execute(f"UPDATE devices SET online=0 WHERE id NOT IN ({marks})", seen)
        else:
            c.execute("UPDATE devices SET online=0")
    return len(items)


def set_device_hello(device_id: str, version: str = "", questions=None) -> None:
    """/api/hello 探测回来只更新版本/题数，不碰 online/last_seen（避免把离线的标成在线）。"""
    with conn() as c:
        if questions is None:
            c.execute("UPDATE devices SET version=? WHERE id=?", (version, device_id))
        else:
            c.execute("UPDATE devices SET version=?, questions=? WHERE id=?",
                      (version, int(questions), device_id))


def set_password(device_id: str, enc: str):
    with conn() as c:
        c.execute("UPDATE devices SET pass_enc=?, session_enc='', session_exp=0 WHERE id=?",
                  (enc, device_id))


def save_session(device_id: str, enc: str, exp: int):
    with conn() as c:
        c.execute("UPDATE devices SET session_enc=?, session_exp=? WHERE id=?",
                  (enc, exp, device_id))


def clear_session(device_id: str):
    with conn() as c:
        c.execute("UPDATE devices SET session_enc='', session_exp=0 WHERE id=?", (device_id,))


def set_auto_apply(device_id: str, value: bool):
    with conn() as c:
        c.execute("UPDATE devices SET auto_apply=? WHERE id=?", (1 if value else 0, device_id))


def update_sync_result(device_id: str, result: str):
    with conn() as c:
        c.execute("UPDATE devices SET last_sync=?, last_result=? WHERE id=?",
                  (int(time.time()), result, device_id))


def delete_device(device_id: str):
    with conn() as c:
        c.execute("DELETE FROM devices WHERE id=?", (device_id,))
        c.execute("DELETE FROM device_children WHERE device_id=?", (device_id,))
        c.execute("DELETE FROM baseline WHERE device_id=?", (device_id,))


def mark_bank_sync(device_id: str, result: dict) -> None:
    """记录题库同步结果，供设备列表和状态页展示。"""
    with conn() as c:
        c.execute("UPDATE devices SET bank_sync_at=?, bank_result=?, bank_message=? WHERE id=?",
                  (int(result.get("at") or time.time()),
                   "ok" if result.get("ok") else "fail",
                   str(result.get("message") or "")[:300],
                   device_id))


def sync_children(device_id: str, children: list[dict]):
    with conn() as c:
        c.execute("DELETE FROM device_children WHERE device_id=?", (device_id,))
        for ch in children:
            c.execute("INSERT OR REPLACE INTO device_children (device_id, child_id, name, has_pin) VALUES (?,?,?,?)",
                      (device_id, ch.get("id", ""), ch.get("name", ""), 1 if ch.get("hasPin") else 0))


def list_children(device_id: str) -> list[dict]:
    with conn() as c:
        rows = c.execute("SELECT * FROM device_children WHERE device_id=? ORDER BY child_id",
                         (device_id,)).fetchall()
    return [{"id": r["child_id"], "name": r["name"] or "默认", "has_pin": bool(r["has_pin"])} for r in rows]


# ---------------------------------------------------------------------------
# 基线
# ---------------------------------------------------------------------------
def upsert_baseline(device_id: str, child_id: str, key: str, value_hash: str, status: str = "ok"):
    with conn() as c:
        c.execute("""INSERT OR REPLACE INTO baseline
                     (device_id, child_id, key, value_hash, status, synced_at)
                     VALUES (?,?,?,?,?,?)""",
                  (device_id, child_id, key, value_hash, status, int(time.time())))


def baseline_map(device_id: str, child_id: str) -> dict[str, tuple[str, str]]:
    """key -> (value_hash, status)：用来跳过「同样的值已经确认设备不接受」的字段。"""
    with conn() as c:
        rows = c.execute("""SELECT key, value_hash, status FROM baseline
                              WHERE device_id=? AND child_id=?""",
                         (device_id, child_id)).fetchall()
    return {r["key"]: (r["value_hash"], r["status"] or "ok") for r in rows}


# ---------------------------------------------------------------------------
# 审计
# ---------------------------------------------------------------------------
def add_audit(run_id: str, device_id: str, device: str, child_id: str, child: str,
              action: str, key: str = "", old=None, new=None, message: str = ""):
    def s(v):
        if v is None:
            return ""
        import json
        try:
            return json.dumps(v, ensure_ascii=False, sort_keys=True)
        except Exception:
            return str(v)

    with conn() as c:
        c.execute("""INSERT INTO audit
                     (ts, run_id, device_id, device, child_id, child, action, key, old_value, new_value, message)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                  (int(time.time()), run_id, device_id, device, child_id, child,
                   action, key, s(old), s(new), message))


def query_audit(limit: int = 200, device_id: str = "", run_id: str = "") -> list[dict]:
    sql = "SELECT * FROM audit WHERE 1=1"
    args: list = []
    if device_id:
        sql += " AND device_id=?"
        args.append(device_id)
    if run_id:
        sql += " AND run_id=?"
        args.append(run_id)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(max(1, min(limit, 2000)))
    with conn() as c:
        rows = c.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def audit_summary(run_id: str) -> dict:
    with conn() as c:
        rows = c.execute("""SELECT device_id, device, action, COUNT(*) n FROM audit
                            WHERE run_id=? GROUP BY device_id, device, action""", (run_id,)).fetchall()
    out: dict = {}
    for r in rows:
        d = out.setdefault(r["device_id"], {"device": r["device"], "changed": 0,
                                            "not_effective": 0, "error": 0, "skip": 0})
        if r["action"] in d:
            d[r["action"]] = r["n"]
    return out


# ---------------------------------------------------------------------------
# 模板
# ---------------------------------------------------------------------------
def get_template() -> dict | None:
    with conn() as c:
        row = c.execute("SELECT * FROM templates WHERE id='default'").fetchone()
    return dict(row) if row else None


def save_template(name: str, yaml_text: str):
    with conn() as c:
        c.execute("""INSERT OR REPLACE INTO templates (id, name, yaml, updated_at)
                     VALUES ('default', ?, ?, ?)""",
                  (name, yaml_text, int(time.time())))


# ---------------------------------------------------------------------------
# 设置（口令等）
# ---------------------------------------------------------------------------
def get_setting(key: str, default: str = "") -> str:
    with conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def set_setting(key: str, value: str) -> None:
    with conn() as c:
        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, str(value)))
