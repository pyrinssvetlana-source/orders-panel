"""Архивация заказов OrdersPanel: перенос папок, восстановление, автоархив.

Зависимости приложения (база, настройки, журнал) подключаются через configure()
в app.py после определения общих функций, поэтому модуль не импортирует app.
"""
import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path

_DEPS = {}


def configure(**kw):
    """Подключает функции приложения: db, kv_get, kv_set, iso_now, actor, audit,
    storage_root, order_base, resolve_root."""
    _DEPS.update(kw)


def _db(): return _DEPS["db"]()
def _kv_get(k, d=""): return _DEPS["kv_get"](k, d)
def _kv_set(k, v): return _DEPS["kv_set"](k, v)
def _iso_now(): return _DEPS["iso_now"]()
def _actor(): return _DEPS["actor"]()
def _audit(*a, **k): return _DEPS["audit"](*a, **k)


def archive_settings():
    return {"enabled": _kv_get("archive_enabled", "1") == "1", "days_done": int(_kv_get("archive_days_done", "14")),
            "days_open": int(_kv_get("archive_days_open", "14")),
            "wait_portfolio": _kv_get("archive_wait_portfolio", "0") == "1",
            "root": _kv_get("archive_root", "")}


def log_archive(o, action, reason, note=""):
    _db().execute("INSERT INTO archive_log(at,order_id,title,action,reason,who,note) VALUES(?,?,?,?,?,?,?)",
                  (_iso_now(), o["id"], o["title"], action, reason, _actor(), note))
    _db().commit()


def move_dir(src, dst):
    """Перенос папки: быстрое переименование на одном диске, иначе копия с проверкой и удаление оригинала."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists(): raise ValueError(f"папка {dst} уже существует")
    try:
        os.rename(src, dst); return
    except OSError:
        pass
    shutil.copytree(src, dst)
    stat = lambda d: (sum(1 for f in d.rglob("*") if f.is_file()),
                      sum(f.stat().st_size for f in d.rglob("*") if f.is_file()))
    if stat(src) != stat(dst):
        shutil.rmtree(dst, ignore_errors=True)
        raise RuntimeError("копия не совпала с оригиналом, перенос отменён")
    shutil.rmtree(src, ignore_errors=True)


def archive_order(oid, reason="manual"):
    o = _db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if not o: raise ValueError("заказ не найден")
    if o["archived"]: raise ValueError("заказ уже в архиве")
    stored = archive_settings()["root"] or "Архив"
    root = _DEPS["resolve_root"](stored)
    leaf, n = o["folder"], 2
    while (root / leaf).exists(): leaf, n = f"{o['folder']}__{n}", n + 1
    src = Path(_DEPS["storage_root"]) / o["folder"]
    if src.exists(): move_dir(src, root / leaf)
    _db().execute("UPDATE orders SET archived=1, archived_at=?, archive_reason=?, archive_root=?, archive_folder=? WHERE id=?",
                  (_iso_now(), reason, stored, leaf, oid)); _db().commit()
    log_archive(o, "archive", reason)
    _audit("archive", "order", oid, note=reason)


def restore_order(oid):
    o = _db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if not o or not o["archived"]: raise ValueError("заказ не в архиве")
    src = _DEPS["order_base"](o)
    dst = Path(_DEPS["storage_root"]) / o["folder"]
    if dst.exists():
        if any(dst.iterdir()): raise ValueError(f"папка {dst} уже существует и не пуста, восстановление отменено")
        dst.rmdir()
    if src.exists(): move_dir(src, dst)
    _db().execute("UPDATE orders SET archived=0, archived_at=NULL, archive_reason=NULL, archive_root=NULL, archive_folder=NULL, "
                  "updated_at=? WHERE id=?", (_iso_now(), oid)); _db().commit()
    log_archive(o, "restore", "manual")
    _audit("restore", "order", oid)


def archive_candidates(st=None):
    """Заказы с рассчитанным сроком архивации (закреплённые и отключённые статусы пропускаются)."""
    st, now_ = st or archive_settings(), datetime.now()
    pf = {r[0]: r[1] for r in _db().execute(
        "SELECT order_id, COUNT(*) FROM files WHERE kind='portfolio' GROUP BY order_id")}
    out = []
    for o in _db().execute("SELECT * FROM orders WHERE archived=0").fetchall():
        days = st["days_done"] if o["status"] == "Выполнен" else st["days_open"]
        if o["keep"] or days <= 0: continue
        upd = o["updated_at"]
        try: base = datetime.strptime(upd, "%Y-%m-%d %H:%M:%S") if upd else now_
        except (TypeError, ValueError): base = now_
        due = base + timedelta(days=days)
        wait = o["status"] == "Выполнен" and st["wait_portfolio"] and not pf.get(o["id"])
        out.append({"o": o, "due": due, "state": "wait" if wait else "ok", "ready": due <= now_ and not wait,
                    "days_left": (due.date() - now_.date()).days})
    return sorted(out, key=lambda c: c["due"])


def run_auto_archive(force=False):
    st = archive_settings()
    if not force:
        after = _DEPS.get("parse_iso", lambda v: None)(_kv_get("archive_start_after"))
        if not st["enabled"] or (after and datetime.now() < after): return 0, []
    done, errs = 0, []
    for c in archive_candidates(st):
        if not c["ready"]: continue
        try:
            archive_order(c["o"]["id"], "auto"); done += 1
        except Exception as e:
            errs.append(f"№{c['o']['id']}: {e}")
    _kv_set("archive_last_run", f"{_iso_now()}|{done}|{len(errs)}")
    return done, errs


def archive_banner():
    st = archive_settings()
    if not st["enabled"]: return {"n": 0}
    return {"n": sum(1 for c in archive_candidates(st) if c["state"] == "ok" and c["days_left"] <= 3)}


def archive_note(o):
    st = archive_settings()
    if o["keep"]: return "Закреплён: автоматически не архивируется."
    if not st["enabled"]: return "Автоархивация выключена в настройках архива."
    c = next((c for c in archive_candidates(st) if c["o"]["id"] == o["id"]), None)
    if not c: return f"Для статуса «{o['status']}» автоархивация выключена."
    d = c["due"].strftime("%d.%m.%Y")
    if c["state"] == "wait": return f"Срок архивации {d}, но заказ ждёт загрузки портфолио."
    if c["ready"]: return "Срок архивации наступил: заказ будет архивирован при ближайшей проверке."
    return f"Автоархивация: {d} (через {max(c['days_left'], 0)} дн.), если не будет активности."
