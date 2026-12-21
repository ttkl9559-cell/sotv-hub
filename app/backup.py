"""数据备份：SQLite 在线备份 + 题库 JSON，按天保留最近 N 份。

总题库只有 NAS 这一份（设备上只是只读快照），所以每天留一份兜底。
"""
import asyncio
import logging
import os
import shutil
import sqlite3
import time

from . import config

log = logging.getLogger("sotv-hub.backup")
_lock = asyncio.Lock()


def _stamp() -> str:
    return time.strftime("%Y%m%d")


def run_once() -> dict:
    """立刻备份一次；同一天重复调用会覆盖当天目录。"""
    day = _stamp()
    target = os.path.join(config.BACKUP_DIR, day)
    os.makedirs(target, exist_ok=True)
    saved = []

    if os.path.exists(config.DB_PATH):
        dst_path = os.path.join(target, "hub.db")
        tmp = dst_path + ".tmp"
        if os.path.exists(tmp):
            os.remove(tmp)
        src = sqlite3.connect(config.DB_PATH, timeout=20.0)
        dst = sqlite3.connect(tmp)
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
            src.close()
        os.replace(tmp, dst_path)
        saved.append("hub.db")

    if os.path.exists(config.BANK_JSON):
        shutil.copy2(config.BANK_JSON, os.path.join(target, "questions.json"))
        saved.append("questions.json")

    removed = _prune()
    info = {"ok": True, "dir": target, "saved": saved, "removed": removed}
    log.info("备份完成 %s（%s），清理 %s 个旧目录", target, ",".join(saved) or "空", removed)
    return info


def _prune() -> int:
    if not os.path.isdir(config.BACKUP_DIR):
        return 0
    dirs = sorted(d for d in os.listdir(config.BACKUP_DIR)
                  if os.path.isdir(os.path.join(config.BACKUP_DIR, d)))
    drop = dirs[:-config.BANK_KEEP_BACKUPS] if len(dirs) > config.BANK_KEEP_BACKUPS else []
    for d in drop:
        shutil.rmtree(os.path.join(config.BACKUP_DIR, d), ignore_errors=True)
    return len(drop)


def history() -> list[dict]:
    if not os.path.isdir(config.BACKUP_DIR):
        return []
    out = []
    for d in sorted(os.listdir(config.BACKUP_DIR), reverse=True):
        full = os.path.join(config.BACKUP_DIR, d)
        if not os.path.isdir(full):
            continue
        size = sum(os.path.getsize(os.path.join(full, f)) for f in os.listdir(full)
                   if os.path.isfile(os.path.join(full, f)))
        out.append({"day": d, "size": size, "files": sorted(os.listdir(full))})
    return out


def has_today() -> bool:
    return os.path.isdir(os.path.join(config.BACKUP_DIR, _stamp()))


async def loop() -> None:
    """每小时刷新一次当天备份；目录按天，保留最近 N 天。"""
    while True:
        try:
            async with _lock:
                await asyncio.to_thread(run_once)
        except Exception as e:  # 备份失败不能影响主服务
            log.warning("备份失败：%s: %s", e.__class__.__name__, e)
        await asyncio.sleep(3600)
