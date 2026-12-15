"""Резервные снимки базы OrdersPanel: создание, проверка, копия во внешнюю папку.

Модуль не зависит от Flask: пути и функции базы передаются явно или через app.py-обёртки.
"""
import shutil
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path


def _db_snapshot(db_path, dest):
    """Консистентная копия базы: учитывает WAL, в отличие от простого копирования файла."""
    try:
        src = sqlite3.connect(db_path, timeout=15)
        try:
            dst = sqlite3.connect(dest)
            try: src.backup(dst)
            finally: dst.close()
        finally: src.close()
    except sqlite3.Error:
        shutil.copy2(db_path, dest)


def make_backup(tag, db_path, key_path, settings_path, backup_dir, offsite=None):
    """Снимок базы, ключа и настроек. Возвращает путь к zip или None."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    d = Path(backup_dir) / f"{ts}_{tag}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        if Path(db_path).exists(): _db_snapshot(db_path, d / "orders.db")
        if Path(key_path).exists(): shutil.copy2(key_path, d / "secret.key")
        if Path(settings_path).exists(): shutil.copy2(settings_path, d / "settings.json")
        zip_path = Path(backup_dir) / f"{ts}_{tag}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in ("orders.db", "secret.key", "settings.json"):
                p = d / f
                if p.exists(): zf.write(p, f)
        con = sqlite3.connect(d / "orders.db")
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("integrity check failed")
        finally:
            con.close()
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        try: zip_path.unlink(missing_ok=True)
        except (NameError, OSError): pass
        return None
    # ротация: храним последние 10 снимков
    zips = sorted(Path(backup_dir).glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in zips[10:]:
        old.unlink(missing_ok=True)
        folder = Path(backup_dir) / old.stem
        if folder.exists(): shutil.rmtree(folder, ignore_errors=True)
    try:
        if offsite:
            offsite(zip_path)                       # копия в облачную/внешнюю папку, если задана
    except Exception:
        pass
    return zip_path


def verify_backup(p):
    """Проверка zip-снимка: в архиве есть orders.db и база целая."""
    try:
        with zipfile.ZipFile(p) as zf:
            names = zf.namelist()
            if "orders.db" not in names: return False, "в архиве нет orders.db"
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                zf.extract("orders.db", td)
                con = sqlite3.connect(Path(td) / "orders.db")
                try:
                    if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        return False, "база внутри повреждена"
                finally:
                    con.close()                      # на Windows без close() временную папку не удалить
        return True, "база целая"
    except Exception as e:
        return False, str(e)


def offsite_copy(zip_path, dest):
    """Копия снимка во внешнюю/облачную папку (настройка BACKUP_CLOUD_DIR)."""
    if not dest: return
    d = Path(dest)
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(zip_path, d / Path(zip_path).name)
    for old in sorted(d.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)[30:]:
        old.unlink(missing_ok=True)
