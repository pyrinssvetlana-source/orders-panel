"""
Панель заказов v2: вход по паролю, роли «менеджер» и «исполнитель»,
уведомления о сроках, файлы по папкам заказов на выбранном диске.

Настройки (в config.txt рядом с программой или в переменных окружения):
    STORAGE_ROOT=D:\\Заказы
    HOST=127.0.0.1      (0.0.0.0 - доступ для всей сети)
    PORT=5000
"""
import os, re, sys, time, json, hashlib, subprocess, shutil, socket, sqlite3, secrets, threading, webbrowser, zipfile
import html as _html
from datetime import datetime, date, timedelta
from functools import wraps
from pathlib import Path
from flask import (Flask, g, render_template_string, request, redirect,
                   url_for, send_file, abort, flash, session, get_flashed_messages)
from werkzeug.security import generate_password_hash, check_password_hash

BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent

CONFIG_FILE = BASE / "config.txt"

def read_config_text():
    """config.txt может быть в UTF-8 или в ANSI (cp1251) - читаем оба варианта."""
    try: raw = CONFIG_FILE.read_bytes()
    except OSError: return ""
    for enc in ("utf-8-sig", "cp1251"):
        try: return raw.decode(enc)
        except UnicodeDecodeError: pass
    return ""

SETTINGS = Path(os.environ.get("APPDATA") or Path.home() / ".config") / "OrdersPanel" / "settings.json"

def load_settings():
    try: return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError): return {}

def save_settings(d):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

def cfg(key, default):
    settings = load_settings()
    # env PORT=0 (часто появляется в Git Bash) не должен перебивать настройки
    if key == "PORT":
        v = settings.get(key)
        if v and str(v).strip() not in ("", "0"):
            return str(v).strip()
    if os.environ.get(key):
        return os.environ[key]
    if settings.get(key):
        return settings[key]
    for line in read_config_text().splitlines():
        if line.strip().upper().startswith(key + "="):
            v = line.split("=", 1)[1].strip().strip('"\'')
            if v: return v
    return default

STORAGE_NOTE = ""
STORAGE_ROOT = Path(cfg("STORAGE_ROOT", str(BASE / "storage"))).resolve()
try:
    STORAGE_ROOT.mkdir(parents=True, exist_ok=True)
except OSError as e:                      # диска нет или нет прав - работаем рядом с программой
    STORAGE_NOTE = f"ВНИМАНИЕ: не удалось открыть {STORAGE_ROOT} ({e}). Файлы будут в {BASE / 'storage'}"
    STORAGE_ROOT = BASE / "storage"
    STORAGE_ROOT.mkdir(parents=True, exist_ok=True)
DB_PATH = STORAGE_ROOT / "orders.db"
KEY_PATH = STORAGE_ROOT / "secret.key"

KINDS = {"material": "материалы", "result": "готовые_работы", "portfolio": "портфолио", "source": "исходники_портфолио"}

TEMPLATES_HTML = """<!doctype html><html><head><meta charset='utf-8'><title>Шаблоны</title>
<style>body{font-family:system-ui;margin:20px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:6px}input,textarea,select{padding:4px}</style></head><body>
<h2>Шаблоны заказов</h2>
<form method=post action='/template/new' style='margin-bottom:20px'>
<input name=name placeholder='Имя шаблона' required> <input name=title placeholder='Название заказа' required>
<input name=deadline_days type=number value=0 min=0 placeholder='Срок через (дней)'>
<select name=client_id><option value=''>— клиент —</option>{% for c in clients %}<option value='{{c.id}}'>{{c.name}}</option>{% endfor %}</select><br>
<textarea name=description placeholder='Описание' rows=2 cols=60></textarea><br>
<button>Сохранить шаблон</button></form>
<table><tr><th>Имя</th><th>Заказ</th><th>Клиент</th><th>Срок (дн.)</th><th></th></tr>
{% for t in rows %}<tr><td>{{t.name}}</td><td>{{t.title}}</td><td>{{t.client_name or '—'}}</td><td>{{t.deadline_days}}</td>
<td><form method=post action='/template/{{t.id}}/apply' style='display:inline'><button>Создать заказ</button></form>
<form method=post action='/template/{{t.id}}/delete' style='display:inline'><button>Удалить</button></form></td></tr>{% endfor %}
</table><p><a href='/'>Назад</a></p></body></html>"""

AUDIT_HTML = """<!doctype html><html><head><meta charset='utf-8'><title>Журнал</title>
<style>body{font-family:system-ui;margin:20px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:6px;font-size:13px}</style></head><body>
<h2>Журнал изменений</h2>
<table><tr><th>Время</th><th>Пользователь</th><th>Действие</th><th>Объект</th><th>ID</th><th>Было</th><th>Стало</th></tr>
{% for r in rows %}<tr><td>{{r['at']}}</td><td>{{r['username']}}</td><td>{{r['action']}}</td><td>{{r['entity']}}</td><td>{{r['entity_id']}}</td><td>{{r['old_value']}}</td><td>{{r['new_value']}}</td></tr>{% endfor %}
</table><p><a href='/'>Назад</a></p></body></html>"""

BACKUPS_HTML = """<!doctype html><html><head><meta charset='utf-8'><title>Снимки</title>
<style>body{font-family:system-ui;margin:20px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:6px}button{padding:4px 8px}</style></head><body>
<h2>Резервные снимки</h2>
<form method=post action='/backups/make'><button>Сделать снимок сейчас</button></form>
<table><tr><th>Файл</th><th>Размер</th><th>Дата</th><th></th></tr>
{% for it in items %}<tr><td>{{it.name}}</td><td>{{it.size}}</td><td>{{it.mtime}}</td>
<td><form method=post action='/backups/restore' style='display:inline'><input type=hidden name=name value='{{it.name}}'><button>Восстановить</button></form></td></tr>{% endfor %}
</table><p><a href='/settings'>Назад</a></p></body></html>"""
STATUSES = ["Новый", "В работе", "На проверке", "Выполнен"]
EXECUTOR_STATUSES = ["В работе", "На проверке"]
TASK_STATUSES = ["Новая", "В работу", "Выполнена", "Отменена"]
ORDER_SOURCES = ["Сайт", "Телефон", "Telegram", "WhatsApp", "Рекомендация", "Повторный клиент"]
ROLES = {"manager": "Менеджер", "executor": "Исполнитель", "viewer": "Наблюдатель"}
SOON_DAYS = 2
APP_VERSION = "3.7.0"
SOON_ARCHIVE_DAYS = 7                                # за сколько дней показывать «Скоро в архив»

app = Flask(__name__)
app.jinja_env.globals["ORDER_SOURCES"] = ORDER_SOURCES
if not KEY_PATH.exists(): KEY_PATH.write_text(secrets.token_hex(32))
app.secret_key = KEY_PATH.read_text()
app.config.update(MAX_CONTENT_LENGTH=2 * 1024**3, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_HTTPONLY=True)


# ---------- база ----------
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH); g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d: d.close()

def init_db():
    with sqlite3.connect(DB_PATH) as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
            full_name TEXT, password_hash TEXT NOT NULL, role TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS orders(
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, client TEXT,
            description TEXT, deadline TEXT, status TEXT DEFAULT 'Новый',
            folder TEXT NOT NULL DEFAULT '', created TEXT, assignee_id INTEGER,
            share_token TEXT);
        CREATE TABLE IF NOT EXISTS clients(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, phone TEXT, email TEXT,
            notes TEXT, regular INTEGER DEFAULT 0, photo TEXT, folder TEXT, created TEXT,
            telegram TEXT, whatsapp TEXT);
        CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS archive_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, order_id INTEGER, title TEXT,
            action TEXT, reason TEXT, who TEXT, note TEXT);
        CREATE TABLE IF NOT EXISTS agent_samples(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, filename TEXT, uploaded TEXT, status TEXT, error TEXT,
            style TEXT, measured TEXT, width INTEGER, height INTEGER, notes TEXT, active INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS agent_runs(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, created TEXT, status TEXT, step TEXT, error TEXT,
            sample_id INTEGER, note TEXT, who TEXT, parent_id INTEGER, opts TEXT, spec TEXT, outputs TEXT, comment TEXT,
            tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS files(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
            kind TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, uploaded TEXT,
            approval TEXT DEFAULT 'pending');
        CREATE TABLE IF NOT EXISTS file_versions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, file_id INTEGER NOT NULL,
            version INTEGER NOT NULL, name TEXT NOT NULL, size INTEGER,
            uploaded TEXT, path TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
            author_type TEXT NOT NULL, author_name TEXT, text TEXT NOT NULL,
            file_id INTEGER, created TEXT);
        CREATE TABLE IF NOT EXISTS tasks(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
            title TEXT NOT NULL, description TEXT, assignee_id INTEGER,
            due TEXT, status TEXT DEFAULT 'Новая', priority INTEGER DEFAULT 0,
            created TEXT, updated TEXT, created_by INTEGER);
        CREATE TABLE IF NOT EXISTS task_files(
            task_id INTEGER NOT NULL, file_id INTEGER NOT NULL,
            PRIMARY KEY(task_id, file_id));
        CREATE TABLE IF NOT EXISTS audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
            user_id INTEGER, username TEXT, action TEXT NOT NULL,
            entity TEXT NOT NULL, entity_id INTEGER,
            old_value TEXT, new_value TEXT, note TEXT);
        CREATE TABLE IF NOT EXISTS order_templates(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            title TEXT NOT NULL, description TEXT, client_id INTEGER,
            deadline_days INTEGER DEFAULT 0, created_by INTEGER, created TEXT);
        CREATE TABLE IF NOT EXISTS notifications(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
            kind TEXT NOT NULL, entity TEXT, entity_id INTEGER,
            title TEXT NOT NULL, body TEXT, link TEXT, created TEXT NOT NULL,
            read INTEGER DEFAULT 0, read_at TEXT);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_notif_unique ON notifications(user_id, kind, entity_id);
        CREATE TABLE IF NOT EXISTS payments(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
            amount REAL NOT NULL DEFAULT 0, note TEXT, who TEXT, created TEXT);
        CREATE TABLE IF NOT EXISTS annotations(
            id INTEGER PRIMARY KEY AUTOINCREMENT, file_id INTEGER NOT NULL, order_id INTEGER NOT NULL,
            x REAL, y REAL, text TEXT NOT NULL, author_type TEXT, author_name TEXT, created TEXT);
        CREATE TABLE IF NOT EXISTS share_access(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, token TEXT, at TEXT, ip TEXT, action TEXT);
        CREATE TABLE IF NOT EXISTS trash(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, kind TEXT, name TEXT,
            size INTEGER, path TEXT, deleted TEXT, who TEXT);
        CREATE TABLE IF NOT EXISTS services(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, price REAL DEFAULT 0,
            unit TEXT, active INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS quote_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, name TEXT NOT NULL,
            qty REAL DEFAULT 1, price REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS quick_replies(
            id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, created TEXT);
        """)
        cols = [r[1] for r in c.execute("PRAGMA table_info(orders)")]
        if "assignee_id" not in cols:                      # обновление со старой версии
            c.execute("ALTER TABLE orders ADD COLUMN assignee_id INTEGER")
        for col in ("telegram", "whatsapp"):               # новые контакты клиента
            if col not in [r[1] for r in c.execute("PRAGMA table_info(clients)")]:
                c.execute(f"ALTER TABLE clients ADD COLUMN {col} TEXT")
        if "client_id" not in cols:
            c.execute("ALTER TABLE orders ADD COLUMN client_id INTEGER")
        if "share_token" not in cols:
            c.execute("ALTER TABLE orders ADD COLUMN share_token TEXT")
        fcols = [r[1] for r in c.execute("PRAGMA table_info(files)")]
        if "approval" not in fcols:
            c.execute("ALTER TABLE files ADD COLUMN approval TEXT DEFAULT 'pending'")
        for (nm,) in c.execute("SELECT DISTINCT client FROM orders WHERE client_id IS NULL AND client<>''").fetchall():
            cur = c.execute("INSERT INTO clients(name,created) VALUES(?,?)", (nm, datetime.now().strftime("%d.%m.%Y %H:%M")))
            c.execute("UPDATE orders SET client_id=? WHERE client=? AND client_id IS NULL", (cur.lastrowid, nm))
        for col, typ in (("archived", "INTEGER DEFAULT 0"), ("archived_at", "TEXT"), ("archive_reason", "TEXT"),
                         ("archive_root", "TEXT"), ("archive_folder", "TEXT"), ("keep", "INTEGER DEFAULT 0"), ("updated_at", "TEXT")):
            if col not in [r[1] for r in c.execute("PRAGMA table_info(orders)")]:
                c.execute(f"ALTER TABLE orders ADD COLUMN {col} {typ}")
        fmt = "%Y-%m-%d %H:%M:%S"                         # последняя активность старых заказов: по дате создания и файлов
        for oid, created in c.execute("SELECT id, created FROM orders WHERE updated_at IS NULL").fetchall():
            stamps, dts = [created] + [r[0] for r in c.execute("SELECT uploaded FROM files WHERE order_id=?", (oid,))], []
            for st_ in stamps:
                try: dts.append(datetime.strptime(st_, "%d.%m.%Y %H:%M"))
                except (TypeError, ValueError): pass
            c.execute("UPDATE orders SET updated_at=? WHERE id=?", ((max(dts) if dts else datetime.now()).strftime(fmt), oid))
        # льготный период: первые сутки после появления архива ничего не архивируется автоматически
        c.execute("INSERT OR IGNORE INTO kv(key,value) VALUES('archive_start_after', ?)", ((datetime.now() + timedelta(days=1)).strftime(fmt),))
        # таймер задачи: накопленное время и момент старта
        for col, typ in (("timer_seconds", "INTEGER DEFAULT 0"), ("timer_started", "TEXT")):
            if col not in [r[1] for r in c.execute("PRAGMA table_info(tasks)")]:
                c.execute(f"ALTER TABLE tasks ADD COLUMN {col} {typ}")
        for col, typ in (("amount", "REAL DEFAULT 0"), ("paid", "REAL DEFAULT 0"),
                         ("share_expires", "TEXT"), ("share_pin_hash", "TEXT"),
                         ("share_revoked", "INTEGER DEFAULT 0")):
            if col not in [r[1] for r in c.execute("PRAGMA table_info(orders)")]:
                c.execute(f"ALTER TABLE orders ADD COLUMN {col} {typ}")
        if "portal_token" not in [r[1] for r in c.execute("PRAGMA table_info(clients)")]:
            c.execute("ALTER TABLE clients ADD COLUMN portal_token TEXT")
        if "preflight" not in [r[1] for r in c.execute("PRAGMA table_info(files)")]:
            c.execute("ALTER TABLE files ADD COLUMN preflight TEXT")
        if "source" not in [r[1] for r in c.execute("PRAGMA table_info(orders)")]:
            c.execute("ALTER TABLE orders ADD COLUMN source TEXT")
        if not c.execute("SELECT COUNT(*) FROM services").fetchone()[0]:
            for nm, pr, un in (("Дизайн макета", 0, "шт"), ("Вёрстка", 0, "шт"), ("Печать", 0, "шт"), ("Доработка", 0, "час")):
                c.execute("INSERT INTO services(name,price,unit) VALUES(?,?,?)", (nm, pr, un))
        c.execute("UPDATE agent_runs SET status='error', error='Прервано перезапуском программы' WHERE status IN ('queued','running')")
        c.execute("UPDATE agent_samples SET status='error', error='Изучение прервано перезапуском программы' WHERE status='studying'")

BACKUP_DIR = STORAGE_ROOT / "backups"
UPDATE_DIR = STORAGE_ROOT / "updates"
BACKUP_DIR.mkdir(parents=True, exist_ok=True)

def make_backup(tag="auto"):
    """Снимок БД и файлов хранилища. Возвращает путь к zip или None."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    d = BACKUP_DIR / f"{ts}_{tag}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        if DB_PATH.exists(): shutil.copy2(DB_PATH, d / "orders.db")
        if KEY_PATH.exists(): shutil.copy2(KEY_PATH, d / "secret.key")
        if SETTINGS.exists(): shutil.copy2(SETTINGS, d / "settings.json")
        zip_path = BACKUP_DIR / f"{ts}_{tag}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in ("orders.db", "secret.key", "settings.json"):
                p = d / f
                if p.exists(): zf.write(p, f)
        with sqlite3.connect(d / "orders.db") as c:
            if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("integrity check failed")
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        try: zip_path.unlink(missing_ok=True)
        except NameError: pass
        return None
    # ротация: храним последние 10 снимков
    zips = sorted(BACKUP_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in zips[10:]:
        old.unlink(missing_ok=True)
        folder = BACKUP_DIR / old.stem
        if folder.exists(): shutil.rmtree(folder, ignore_errors=True)
    return zip_path

def auto_backup():
    today = datetime.now().strftime("%Y%m%d")
    if not list(BACKUP_DIR.glob(f"{today}_*.zip")):
        make_backup("auto")


def scheduled_backup_loop():
    try:
        hours = int(cfg("BACKUP_INTERVAL_HOURS", "24"))
    except (ValueError, TypeError):
        hours = 24
    if hours < 1:
        hours = 24
    interval = hours * 3600
    while True:
        time.sleep(interval)
        try:
            make_backup("scheduled")
        except Exception:
            pass


def _parse_version(s):
    s = str(s or "").strip().lstrip("vV")
    parts = []
    for chunk in s.split("."):
        num = ""
        for ch in chunk:
            if ch.isdigit(): num += ch
            else: break
        parts.append(int(num or 0))
    while len(parts) < 3: parts.append(0)
    return tuple(parts[:3])


def check_for_update():
    """Возвращает (новая_версия, путь_к_новому_exe) или None."""
    try:
        UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    vf = UPDATE_DIR / "version.txt"
    if not vf.exists():
        return None
    try:
        new_ver = vf.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    except Exception:
        return None
    if _parse_version(new_ver) <= _parse_version(APP_VERSION):
        return None
    # ищем exe
    candidates = list(UPDATE_DIR.glob("*.exe"))
    if not candidates:
        return None
    # предпочитаем имя, указанное во второй строке version.txt
    preferred = None
    try:
        lines = vf.read_text(encoding="utf-8").strip().splitlines()
        if len(lines) > 1 and lines[1].strip():
            preferred = lines[1].strip()
    except Exception:
        pass
    if preferred:
        for c in candidates:
            if c.name == preferred:
                return new_ver, c
    # иначе самый свежий
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return new_ver, candidates[0]


def apply_update(new_exe):
    """Создаёт updater-батник, запускает его и завершает приложение."""
    import subprocess, tempfile
    target = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    bat = Path(tempfile.gettempdir()) / "orderspanel_update.bat"
    bat.write_text(
        "@echo off\n"
        "timeout /t 2 /nobreak >nul\n"
        f'copy /y "{new_exe}" "{target}" >nul\n'
        f'start "" "{target}"\n'
        "del \"%~f0\"\n",
        encoding="cp1251",
    )
    subprocess.Popen(["cmd", "/c", str(bat)], creationflags=0x00000008)  # DETACHED_PROCESS
    os._exit(0)


# ---------- доступ ----------
@app.before_request
def load_user():
    g.user = None
    if request.endpoint in ("static", "pwa_manifest", "pwa_sw", "pwa_icon"): return
    if request.path.startswith("/s/") or request.path.startswith("/brief") or request.path.startswith("/c/"): return
    if db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        if request.endpoint not in ("setup", "login_storage"): return redirect(url_for("setup"))
        return
    uid = session.get("uid")
    if uid: g.user = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not g.user and request.endpoint not in ("login", "setup", "login_storage"):
        return redirect(url_for("login"))

def manager_only(f):
    @wraps(f)
    def w(*a, **k):
        if g.user["role"] != "manager": abort(403)
        return f(*a, **k)
    return w

def is_mgr(): return g.user["role"] == "manager"

def can_view_all(): return g.user["role"] in ("manager", "viewer")

@app.before_request
def viewer_readonly():
    """Наблюдатель видит данные, но ничего не меняет."""
    u = getattr(g, "user", None)
    if request.method == "POST" and u and u["role"] == "viewer":
        abort(403)

def get_order(oid):
    o = db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone() or abort(404)
    if not can_view_all() and o["assignee_id"] != g.user["id"]: abort(403)
    return o


def get_order_by_token(token):
    r = db().execute("SELECT * FROM orders WHERE share_token=?", (token,)).fetchone()
    return r


def ensure_share_token(oid):
    o = db().execute("SELECT share_token FROM orders WHERE id=?", (oid,)).fetchone()
    if not o: return None
    tok = o["share_token"]
    if not tok:
        import secrets
        tok = secrets.token_urlsafe(16)
        db().execute("UPDATE orders SET share_token=? WHERE id=?", (tok, oid)); db().commit()
    return tok


@app.route("/order/<int:oid>/share", methods=["POST"])
@manager_only
def share_order(oid):
    o = get_order(oid)
    tok = ensure_share_token(oid)
    url = url_for("client_view", token=tok, _external=True)
    return redirect(url_for("order", oid=oid, shared=1))


@app.route("/order/<int:oid>/message", methods=["POST"])
@manager_only
def add_message(oid):
    o = get_order(oid)
    text = request.form.get("text", "").strip()
    if text:
        db().execute("INSERT INTO messages(order_id,author_type,author_name,text,created) VALUES(?,?,?,?,?)",
            (oid, "manager", (g.user["full_name"] or g.user["username"]), text, datetime.now().strftime("%d.%m.%Y %H:%M")))
        db().commit(); touch(oid)
        push(f"💬 Заказ №{oid}: {g.user['full_name'] or g.user['username']} — {text[:300]}")
    return redirect(url_for("order", oid=oid) + "#chat")


@app.route("/s/<token>/message", methods=["POST"])
def client_message(token):
    o = client_order_or_404(token)
    text = request.form.get("text", "").strip()
    if text:
        db().execute("INSERT INTO messages(order_id,author_type,author_name,text,created) VALUES(?,?,?,?,?)",
            (o["id"], "client", o["client"] or "Клиент", text, datetime.now().strftime("%d.%m.%Y %H:%M")))
        db().commit(); touch(o["id"])
        push(f"💬 Клиент по заказу №{o['id']}: {text[:300]}")
    return redirect(url_for("client_view", token=token) + "#chat")


@app.route("/dashboard")
@manager_only
def dashboard():
    import datetime as _dt
    allo = db().execute("SELECT * FROM orders WHERE archived=0").fetchall()
    cmap = {r["id"]: r for r in db().execute("SELECT * FROM clients")}
    # статусы
    status_counts = {}
    for o in allo:
        status_counts[o["status"]] = status_counts.get(o["status"], 0) + 1
    # по дням (последние 30 дней)
    today = _dt.date.today()
    days = [(today - _dt.timedelta(days=i)) for i in range(29, -1, -1)]
    day_counts = {d.isoformat(): 0 for d in days}
    for o in allo:
        c = (o["created"] or "")[:10]
        # created формат dd.mm.YYYY -> конвертируем
        try:
            if "." in c:
                dd, mm, yyyy = c.split(".")
                c = f"{yyyy}-{mm}-{dd}"
        except Exception:
            pass
        if c in day_counts:
            day_counts[c] += 1
    # топ клиентов
    client_counts = {}
    for o in allo:
        cid = o["client_id"]
        name = (cmap.get(cid)["name"] if cmap.get(cid) else (o["client"] or "Без клиента"))
        client_counts[name] = client_counts.get(name, 0) + 1
    top_clients = sorted(client_counts.items(), key=lambda x: -x[1])[:5]
    # просроченные
    late = 0
    for o in allo:
        if o["deadline"]:
            try:
                if _dt.date.fromisoformat(o["deadline"]) < today and o["status"] not in ("Выполнен", "Отменён"):
                    late += 1
            except ValueError:
                pass
    total_amount = sum(float(o["amount"] or 0) for o in allo)
    total_paid = sum(order_paid(o["id"]) for o in allo)
    html = """<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>Дашборд</title>
<style>body{font-family:system-ui,sans-serif;max-width:900px;margin:24px auto;padding:0 16px}
h1{font-size:22px} .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:16px 0}
.card{background:#f4f6f8;border-radius:10px;padding:14px} .card b{font-size:24px;display:block}
.bar{height:14px;background:#0f766e;border-radius:4px;margin:2px 0} .row{display:flex;align-items:center;gap:8px}
.mute{color:#64748b;font-size:12px}</style></head><body>
<a href="{{ url_for('index') }}">← К заказам</a> · <a href="/reports">Отчёты</a> · <a href="/calendar">Календарь</a><h1>Дашборд</h1>
<div class="grid">
{% for s,c in status_counts.items() %}<div class="card"><span class="mute">{{ s }}</span><b>{{ c }}</b></div>{% endfor %}
<div class="card"><span class="mute">Всего активных</span><b>{{ total }}</b></div>
<div class="card"><span class="mute">Просроченные</span><b>{{ late }}</b></div>
<div class="card"><span class="mute">Сумма активных заказов</span><b>{{ total_amount|money }}</b></div>
<div class="card"><span class="mute">Оплачено</span><b>{{ total_paid|money }}</b></div>
<div class="card"><span class="mute">Долг</span><b>{{ (total_amount-total_paid)|money }}</b></div>
</div>
<h2>Заказы по дням (30 дн.)</h2>
{% for d,c in day_items %}<div class="row"><span style="width:90px;font-size:12px">{{ d }}</span><div class="bar" style="width:{{ (c*20) if c else 2 }}px"></div><span class="mute">{{ c }}</span></div>{% endfor %}
<h2>Топ клиентов</h2>
{% for name,c in top_clients %}<div class="row"><span style="flex:1">{{ name }}</span><b>{{ c }}</b></div>{% endfor %}
</body></html>"""
    from flask import render_template_string
    day_items = [(d, day_counts[d]) for d in day_counts]
    return render_template_string(html, status_counts=status_counts, total=len(allo), late=late,
                                 day_items=day_items, top_clients=top_clients,
                                 total_amount=total_amount, total_paid=total_paid)


@app.route("/order/<int:oid>/export", methods=["POST"])
@manager_only
def export_order(oid):
    o = get_order(oid)
    base = order_base(o)
    import zipfile, io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        card = (f"Заказ №{o['id']}: {o['title']}\n"
                f"Клиент: {o['client'] or ''}\nСтатус: {o['status']}\n"
                f"Срок: {o['deadline'] or '—'}\nСоздан: {o['created']}\n"
                f"Описание:\n{o['description'] or ''}\n")
        zf.writestr(f"order_{o['id']}_card.txt", card)
        if base.exists():
            for root, _, files in os.walk(base):
                for fn in files:
                    fp = Path(root) / fn
                    try:
                        zf.write(fp, fp.relative_to(base))
                    except Exception:
                        pass
    buf.seek(0)
    from flask import send_file
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name=f"order_{oid}.zip")


@app.route("/s/<token>")
def client_view(token):
    o = db().execute("SELECT * FROM orders WHERE share_token=?", (token,)).fetchone()
    if not o: abort(404)
    state = share_state(o)
    log_share(o, "open")
    if state == "revoked":
        return simple_page("Ссылка отключена", "<p>Доступ к этому заказу закрыт менеджером. Попросите новую ссылку.</p>")
    if state == "expired":
        return simple_page("Срок ссылки истёк", f"<p>Ссылка на заказ №{o['id']} действовала до {_html.escape(o['share_expires'] or '')}. Попросите менеджера выдать новую.</p>")
    if not share_authorized(token, o):
        body = ("<p>Введите код доступа, который сообщил менеджер.</p>"
                f"<form method='post' action='{url_for('client_pin', token=token)}'>"
                "<input name='pin' type='password' required autofocus style='padding:9px;width:200px'> "
                "<button>Открыть</button></form>")
        return simple_page("Заказ защищён кодом", body)
    files = db().execute("SELECT * FROM files WHERE order_id=? ORDER BY id DESC", (o["id"],)).fetchall()
    msgs = db().execute("SELECT * FROM messages WHERE order_id=? ORDER BY id ASC", (o["id"],)).fetchall()
    anns = db().execute("SELECT * FROM annotations WHERE order_id=? ORDER BY id", (o["id"],)).fetchall()
    amap = {}
    for a in anns: amap.setdefault(a["file_id"], []).append(a)
    cl = db().execute("SELECT * FROM clients WHERE id=?", (o["client_id"],)).fetchone() if o["client_id"] else None
    paid = order_paid(o["id"]); amount = float(o["amount"] or 0)
    html = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Заказ №{{ o.id }}</title>
<style>
body{font-family:system-ui,'Segoe UI',sans-serif;max-width:760px;margin:24px auto;padding:0 16px;color:#0f172a;line-height:1.5;background:#f4f6f4}
h1{font-size:22px;margin-bottom:4px}h2{font-size:17px;margin:24px 0 8px}
.mute{color:#64748b;font-size:13px}.st{display:inline-block;padding:2px 9px;border-radius:12px;background:#e8ece9;font-size:12px}
.card{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:14px;margin:10px 0}
.file{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:12px;margin:10px 0}
.frow{display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap}
.fname{font-weight:600;color:#0f766e;text-decoration:none}
.appr{font-size:11px;padding:2px 8px;border-radius:10px;white-space:nowrap}
.appr.pending{background:#fff3cd;color:#856404}.appr.approved{background:#d4edda;color:#155724}.appr.rejected{background:#f8d7da;color:#721c24}
.preview{position:relative;display:inline-block;max-width:100%;cursor:crosshair;margin-top:8px}
.preview img{max-width:100%;max-height:420px;display:block;border-radius:8px;border:1px solid #e2e8f0}
.dot{position:absolute;width:22px;height:22px;border-radius:50%;background:#b4472f;color:#fff;font-size:12px;
 display:flex;align-items:center;justify-content:center;transform:translate(-50%,-50%);box-shadow:0 0 0 2px #fff;cursor:help}
.noteform{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}.noteform input{flex:1;min-width:180px;padding:7px;border:1px solid #ccd5cf;border-radius:6px}
.noteform button,.btn{background:#0f766e;color:#fff;border:0;border-radius:6px;padding:7px 12px;cursor:pointer;text-decoration:none;font-size:13px}
.btn.ghost{background:#fff;color:#0f766e;border:1px solid #0f766e}
.note{font-size:13px;background:#fdf3f0;border-left:3px solid #b4472f;padding:6px 9px;margin:6px 0;border-radius:4px}
.chat{max-height:320px;overflow-y:auto}.msg{padding:7px 10px;margin:5px 0;border-radius:9px;max-width:85%;font-size:14px}
.msg.manager{background:#e8f0fe;margin-left:auto}.msg.client{background:#f1f3f1}
.money{display:flex;gap:12px;flex-wrap:wrap}.money div{flex:1;min-width:130px}.money b{display:block;font-size:18px}
textarea{width:100%;padding:8px;border:1px solid #ccd5cf;border-radius:6px;font:inherit}
@media print{body{background:#fff}.noteform,.btn{display:none}}
</style></head><body>
{% for m in get_flashed_messages() %}<div style="background:#fff3cd;color:#856404;padding:10px 12px;border-radius:8px;margin:8px 0">{{ m }}</div>{% endfor %}
<h1>Заказ №{{ o.id }}: {{ o.title }}</h1>
<p class="mute">Клиент: {{ cl.name if cl else (o.client or '—') }} · Статус: <span class="st">{{ o.status }}</span> · Срок: {{ o.deadline or '—' }}</p>
{% if o.description %}<div class="card">{{ o.description }}</div>{% endif %}
{% if amount or paid %}<div class="card"><h2 style="margin:0 0 8px">Оплата</h2><div class="money">
  <div><span class="mute">Стоимость</span><b>{{ amount|money }}</b></div>
  <div><span class="mute">Оплачено</span><b>{{ paid|money }}</b></div>
  <div><span class="mute">Остаток</span><b>{{ (amount - paid)|money }}</b></div>
</div></div>{% endif %}
<h2 id="files">Файлы и согласование</h2>
{% if files %}{% for f in files %}{% set ap = f.approval or 'pending' %}{% set is_img = f.name.lower().endswith(('.jpg','.jpeg','.png','.webp','.gif','.bmp','.svg')) %}
<div class="file" id="file-{{ f.id }}">
  <div class="frow">
    <div style="flex:1;min-width:200px">
      <a class="fname" href="/s/{{ token }}/f/{{ f.id }}">{{ f.name }}</a>
      <span class="mute">({{ (f.size or 0)//1024 }} КБ)</span>
      <span class="appr {{ ap }}">{{ 'На проверке' if ap=='pending' else ('Одобрено' if ap=='approved' else 'Отклонено') }}</span>
      {% if ap == 'pending' and not o.archived %}
      <div style="margin-top:8px;display:flex;gap:6px">
        <form method="post" action="/s/{{ token }}/file/{{ f.id }}/approve"><button class="btn">✓ Одобрить</button></form>
        <form method="post" action="/s/{{ token }}/file/{{ f.id }}/reject"><button class="btn ghost">✗ Отклонить</button></form>
      </div>{% endif %}
    </div>
  </div>
  {% if is_img %}
  <div class="preview" data-fid="{{ f.id }}">
    <img src="/s/{{ token }}/f/{{ f.id }}/raw" alt="{{ f.name }}" loading="lazy">
    {% for a in amap.get(f.id, []) %}<span class="dot" style="left:{{ a.x }}%;top:{{ a.y }}%" title="{{ a.text }} — {{ a.author_name }}">{{ loop.index }}</span>{% endfor %}
  </div>
  <form class="noteform" method="post" action="/s/{{ token }}/annotate/{{ f.id }}">
    <input type="hidden" name="x" value="50"><input type="hidden" name="y" value="50">
    <input name="text" placeholder="Замечание: нажмите на макет и опишите, что поправить">
    <button type="submit">Добавить замечание</button>
  </form>
  <p class="mute" style="margin:4px 0 0">Нажмите на изображение, чтобы указать место замечания.</p>
  {% endif %}
  {% for a in amap.get(f.id, []) %}<div class="note"><b>{{ a.author_name or 'Клиент' }}</b> <span class="mute">{{ a.created }}</span><br>{{ a.text }}</div>{% endfor %}
</div>{% endfor %}
{% else %}<p class="mute">Файлов пока нет</p>{% endif %}
<h2 id="chat">Обсуждение</h2>
<div class="card">
<div class="chat">{% for m in msgs %}<div class="msg {{ m.author_type }}"><b>{{ m.author_name }}</b> <span class="mute">{{ m.created }}</span><br>{{ m.text }}</div>{% endfor %}
{% if not msgs %}<p class="mute">Сообщений пока нет.</p>{% endif %}</div>
<form method="post" action="/s/{{ token }}/message" style="margin-top:10px">
  <textarea name="text" rows="2" placeholder="Ваше сообщение..."></textarea>
  <button class="btn" type="submit" style="margin-top:6px">Отправить</button>
</form></div>
<p class="mute" style="margin-top:24px">Ссылка выдана исполнителем. Не передавайте её третьим лицам.</p>
<script>
document.querySelectorAll('.preview').forEach(function(box){
  box.addEventListener('click',function(e){
    var r=box.getBoundingClientRect();
    var x=Math.max(0,Math.min(100,(e.clientX-r.left)/r.width*100));
    var y=Math.max(0,Math.min(100,(e.clientY-r.top)/r.height*100));
    var form=box.parentElement.querySelector('.noteform');
    form.querySelector('input[name=x]').value=x.toFixed(1);
    form.querySelector('input[name=y]').value=y.toFixed(1);
    var old=box.querySelector('.dot.tmp');if(old)old.remove();
    var d=document.createElement('span');d.className='dot tmp';d.style.left=x+'%';d.style.top=y+'%';d.textContent='+';box.appendChild(d);
    form.querySelector('input[name=text]').focus();
  });
});
</script>
</body></html>"""
    return render_template_string(html, o=o, cl=cl, files=files, msgs=msgs, token=token, amap=amap, amount=amount, paid=paid)


def client_file_path(o, fid):
    """Файл заказа для клиентской ссылки: без проверки роли и без get_order."""
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=?", (fid, o["id"])).fetchone() or abort(404)
    p = (kind_dir(o, r["kind"]) / r["name"]).resolve()
    if order_base(o).resolve() not in p.parents: abort(404)
    return r, p

@app.route("/s/<token>/f/<int:fid>")
def client_view_file(token, fid):
    o = client_order_or_404(token)
    r, p = client_file_path(o, fid)
    log_share(o, "download")
    return send_file(p, as_attachment=True, download_name=r["name"])

def index_url(**over):
    """Ссылка на список заказов с сохранением текущих фильтров."""
    args = {**request.args, **over}
    return url_for("index", **{k: v for k, v in args.items() if v})


def due_info(o):
    """(уровень, текст) для заказа со сроком или None."""
    if o["status"] == "Выполнен" or not o["deadline"] or ("archived" in o.keys() and o["archived"]): return None
    try: d = (date.fromisoformat(o["deadline"]) - date.today()).days
    except ValueError: return None
    if d < 0: return ("late", f"просрочен на {-d} дн.")
    if d == 0: return ("soon", "срок сегодня")
    if d <= SOON_DAYS: return ("soon", f"срок через {d} дн.")
    return None
app.jinja_env.globals["due_info"] = due_info
app.jinja_env.globals["index_url"] = index_url
app.jinja_env.globals["ROLES"] = ROLES
app.jinja_env.globals["APP_VERSION"] = APP_VERSION
app.jinja_env.globals["TASK_STATUSES"] = TASK_STATUSES
app.jinja_env.globals["SOON_ARCHIVE_DAYS"] = SOON_ARCHIVE_DAYS
app.jinja_env.globals["SOON_DAYS"] = SOON_DAYS


# ---------- файлы ----------
def clean(name, limit=60):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return (name or "файл")[:limit]

def resolve_root(stored):
    """Корень архива: относительный путь считается от хранилища (переживает перенос хранилища)."""
    p = Path(stored or "Архив"); return p if p.is_absolute() else STORAGE_ROOT / p

def order_base(o):
    """Папка заказа: в хранилище или, если заказ в архиве, в папке архива."""
    if o["archived"]: return resolve_root(o["archive_root"]) / o["archive_folder"]
    return STORAGE_ROOT / o["folder"]

def kind_dir(o, kind):
    d = order_base(o) / KINDS[kind]
    if not o["archived"]: d.mkdir(parents=True, exist_ok=True)
    return d

def unique_path(folder, name):
    p = folder / name; stem, suf, i = p.stem, p.suffix, 1
    while p.exists(): p = folder / f"{stem} ({i}){suf}"; i += 1
    return p

def save_uploads(o, kind, files):
    n, folder = 0, kind_dir(o, kind)
    vdir = folder / ".versions"
    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    for f in files:
        if not f or not f.filename: continue
        name = clean(os.path.basename(f.filename), 150)
        existing = db().execute("SELECT * FROM files WHERE order_id=? AND kind=? AND name=?", (o["id"], kind, name)).fetchone()
        if existing:
            old_path = folder / existing["name"]
            if old_path.exists():
                vdir.mkdir(parents=True, exist_ok=True)
                ver_no = db().execute("SELECT COALESCE(MAX(version),0)+1 FROM file_versions WHERE file_id=?", (existing["id"],)).fetchone()[0]
                vpath = vdir / f"{existing['name']}.v{ver_no}"
                try: shutil.copy2(old_path, vpath)
                except Exception: pass
                db().execute("INSERT INTO file_versions(file_id,version,name,size,uploaded,path) VALUES(?,?,?,?,?,?)",
                    (existing["id"], ver_no, existing["name"], existing["size"], existing["uploaded"], str(vpath)))
            target = folder / name
            f.save(target)
            db().execute("UPDATE files SET size=?, uploaded=? WHERE id=?", (target.stat().st_size, now, existing["id"]))
        else:
            path = unique_path(folder, name); f.save(path)
            db().execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                (o["id"], kind, path.name, path.stat().st_size, now))
        n += 1
    db().commit(); touch(o["id"]); return n

def human(n):
    for u in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024: return f"{n:.0f} {u}" if u == "Б" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} ТБ"
app.jinja_env.filters["human"] = human
def fmt_time(sec):
    """Секунды -> ЧЧ:ММ:СС."""
    sec = int(sec or 0)
    h, r = divmod(sec, 3600); m, s = divmod(r, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"
app.jinja_env.filters["fmt_time"] = fmt_time

SECTIONS = {"index": "Заказы", "dashboard": "Дашборд", "tasks_page": "Задачи", "notifications_page": "Уведомления", "agent_page": "ИИ-агент", "portfolio_page": "Портфолио", "archive_page": "Архив", "clients": "Клиенты", "users": "Сотрудники", "settings_page": "Настройки",
            "settings_storage": "Настройки", "update_page": "Обновление", "update_check": "Обновление",
            "update_install": "Обновление", "update_upload": "Обновление", "update_local": "Обновление",
            "backups_page": "Снимки", "templates_page": "Шаблоны", "audit_page": "Журнал",
            "calendar_page": "Календарь", "reports_page": "Отчёты", "services_page": "Услуги и цены",
            "trash_page": "Корзина", "quote_page": "Коммерческое предложение", "compare_versions": "Сравнение версий",
            "share_log": "Журнал доступа", "brief_page": "Заявка", "client_portal": "Личный кабинет", "preflight_page": "Техконтроль"}

@app.context_processor
def inject_section():
    """Название открытого раздела для шапки: (раздел, родитель-ссылка)."""
    ep, va = request.endpoint, request.view_args or {}
    parent = None
    if ep == "clients" and request.args.get("regular"): name = "★ Постоянные клиенты"
    elif ep == "order":
        name, parent = f"Заказ №{va.get('oid')}", ("Заказы", url_for("index"))
        _ts = tasks_for(va.get('oid'))
        g.section_extra = {"taskbtn_label": f"📋 Задачи {sum(1 for t in _ts if t['status'] not in ('Выполнена','Отменена'))}/{len(_ts)}"}
    elif ep == "client":
        try: nm = db().execute("SELECT name FROM clients WHERE id=?", (va.get("cid"),)).fetchone()
        except Exception: nm = None
        name, parent = (nm["name"] if nm else "Клиент"), ("Клиенты", url_for("clients"))
    elif ep == "update_build_page": name, parent = "Сборка обновления", ("Обновление", url_for("update_page"))
    else: name = SECTIONS.get(ep)
    return {"section": name, "section_parent": parent}

@app.context_processor
def inject_portfolio():
    """Счётчики для меню «Портфолио» в шапке."""
    u = getattr(g, "user", None)
    if not u: return {"pf": None}
    where, args = ("1=1", []) if u["role"] in ("manager", "viewer") else ("assignee_id=?", [u["id"]])
    t, d = db().execute("SELECT COUNT(*), COALESCE(SUM(EXISTS(SELECT 1 FROM files f WHERE f.order_id=orders.id "
                        f"AND f.kind='portfolio')), 0) FROM orders WHERE archived=0 AND {where}", args).fetchone()
    n_arch = db().execute(f"SELECT COUNT(*) FROM orders WHERE archived=1 AND {where}", args).fetchone()[0]
    return {"pf": {"total": t, "done": d, "missing": t - d, "archived": n_arch}}

@app.context_processor
def inject_extra():
    u = getattr(g, "user", None)
    if not u: return {"taskbtn_to": None, "taskbtn_label": None}
    parent = getattr(g, "section_parent", None)
    extra = {"taskbtn_to": parent[1] if isinstance(parent, tuple) else None}
    se = getattr(g, "section_extra", None)
    if extra["taskbtn_to"] is not None and se:
        extra["taskbtn_label"] = se.get("taskbtn_label")
    return extra

@app.context_processor
def inject_tasks():
    """Счётчик открытых задач для шапки/меню."""
    u = getattr(g, "user", None)
    if not u: return {"tasks_open": 0}
    if u["role"] == "manager":
        n = db().execute("SELECT COUNT(*) FROM tasks WHERE status NOT IN ('Выполнена','Отменена')").fetchone()[0]
    else:
        n = db().execute("SELECT COUNT(*) FROM tasks WHERE (assignee_id=? OR created_by=?) AND status NOT IN ('Выполнена','Отменена')", (u["id"], u["id"])).fetchone()[0]
    return {"tasks_open": n}

@app.context_processor
def inject_notifications():
    u = getattr(g, "user", None)
    if not u: return {"notif_count": 0}
    try: sync_notifications(u)
    except Exception: pass
    n = db().execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND read=0", (u["id"],)).fetchone()[0]
    return {"notif_count": n}

@app.route("/portfolio")
def portfolio_page():
    sync_all(4)
    tab = request.args.get("tab", "missing")
    if tab not in ("missing", "done", "all"): tab = "missing"
    where, args = ("1=1", []) if can_view_all() else ("o.assignee_id=?", [g.user["id"]])
    rows = db().execute("SELECT o.*, (SELECT COUNT(*) FROM files f WHERE f.order_id=o.id AND f.kind='portfolio') pfn "
                        f"FROM orders o WHERE o.archived=0 AND {where} ORDER BY o.id DESC", args).fetchall()
    done = sum(1 for r in rows if r["pfn"])
    shown = [r for r in rows if tab == "all" or (tab == "done") == bool(r["pfn"])]
    return render("portfolio", rows=shown, tab=tab, cnt={"total": len(rows), "done": done, "missing": len(rows) - done})

def render(view, **kw):
    return render_template_string(PAGE, view=view, user=g.user, root=STORAGE_ROOT, **kw)


# ---------- PWA: манифест, иконки, service worker ----------
_PWA_ICON_CACHE = {}
def _pwa_icon(size):
    if size in _PWA_ICON_CACHE: return _PWA_ICON_CACHE[size]
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (size, size), "#0f766e")
    d = ImageDraw.Draw(img)
    m = size // 5
    d.rounded_rectangle((m, m, size - m, size - m), radius=size // 8, fill="#ffffff")
    d.text((size // 2, size // 2), "З", fill="#0f766e", anchor="mm",
           font_size=size // 2) if False else None
    # текст без шрифта: просто буква через default
    try:
        from PIL import ImageFont
        f = ImageFont.load_default(size=size // 2)
        d.text((size // 2, size // 2), "З", fill="#0f766e", anchor="mm", font=f)
    except Exception:
        d.text((size // 2, size // 2), "З", fill="#0f766e", anchor="mm")
    import io
    buf = io.BytesIO(); img.save(buf, format="PNG"); b = buf.getvalue()
    _PWA_ICON_CACHE[size] = b; return b

@app.route("/manifest.webmanifest")
def pwa_manifest():
    from flask import jsonify
    return jsonify({
        "name": "Панель заказов", "short_name": "Заказы", "start_url": "/",
        "display": "standalone", "background_color": "#f4f6f8", "theme_color": "#0f766e",
        "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}],
    })

@app.route("/icon-<int:size>.png")
def pwa_icon(size):
    if size not in (192, 512): abort(404)
    from flask import Response
    return Response(_pwa_icon(size), mimetype="image/png")

@app.route("/sw.js")
def pwa_sw():
    from flask import Response
    js = """const CACHE='orders-v1';
self.addEventListener('install',function(e){e.waitUntil(caches.open(CACHE).then(function(c){return c.addAll(['/manifest.webmanifest','/icon-192.png','/icon-512.png']);}));self.skipWaiting();});
self.addEventListener('activate',function(e){e.waitUntil(caches.keys().then(function(ks){return Promise.all(ks.filter(function(k){return k!==CACHE;}).map(function(k){return caches.delete(k);}));}));self.clients.claim();});
self.addEventListener('fetch',function(e){var r=e.request;if(r.method!=='GET')return;e.respondWith(fetch(r).then(function(res){if(res.ok&&r.url.indexOf(self.location.origin)===0){var c=res.clone();caches.open(CACHE).then(function(ca){ca.put(r,c);});}return res;}).catch(function(){return caches.match(r);}));});
"""
    return Response(js, mimetype="application/javascript")


# ---------- вход ----------
@app.route("/setup", methods=["GET", "POST"])
def setup():
    if db().execute("SELECT COUNT(*) FROM users").fetchone()[0]: return redirect(url_for("login"))
    if request.method == "POST":
        u, p = request.form["username"].strip(), request.form["password"]
        if not u or len(p) < 6: flash("Логин обязателен, пароль не короче 6 символов")
        else:
            db().execute("INSERT INTO users(username,full_name,password_hash,role) VALUES(?,?,?,'manager')",
                (u, request.form.get("full_name", "").strip() or u, generate_password_hash(p)))
            db().commit(); flash("Менеджер создан. Войдите.")
            return redirect(url_for("login"))
    return render("setup")

LOGIN_FAILS = {}                                     # ip -> время неудачных попыток

def login_locked(ip):
    t = time.time(); LOGIN_FAILS[ip] = [x for x in LOGIN_FAILS.get(ip, []) if t - x < 600]
    return len(LOGIN_FAILS[ip]) >= 8

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ip = request.remote_addr
        if login_locked(ip):
            flash("Слишком много неверных попыток входа. Подождите 10 минут."); return render("login")
        r = db().execute("SELECT * FROM users WHERE username=?", (request.form["username"].strip(),)).fetchone()
        if r and check_password_hash(r["password_hash"], request.form["password"]):
            LOGIN_FAILS.pop(ip, None); session.clear(); session["uid"] = r["id"]; return redirect(url_for("index"))
        LOGIN_FAILS.setdefault(ip, []).append(time.time()); flash("Неверный логин или пароль")
    return render("login")

@app.route("/logout")
def logout():
    session.clear(); return redirect(url_for("login"))

def set_storage_root(new):
    """Переключает папку хранилища без перезапуска программы."""
    global STORAGE_ROOT, DB_PATH, KEY_PATH, BACKUP_DIR, UPDATE_DIR, TRASH_DIR
    STORAGE_ROOT = new
    DB_PATH = new / "orders.db"
    KEY_PATH = new / "secret.key"
    BACKUP_DIR = new / "backups"
    UPDATE_DIR = new / "updates"
    TRASH_DIR = new / "Корзина"
    try: TRASH_DIR.mkdir(parents=True, exist_ok=True)
    except OSError: pass
    init_db()
    try:
        if KEY_PATH.exists(): app.secret_key = KEY_PATH.read_text().strip()
    except OSError: pass
    session.clear()

@app.route("/login/storage", methods=["POST"])
def login_storage():
    """Выбор папки хранилища до входа в программу (только с этого компьютера)."""
    if not is_local(): abort(403)
    if os.environ.get("STORAGE_ROOT"):
        flash("Папка задана переменной окружения STORAGE_ROOT — из программы её не сменить")
        return redirect(url_for("login"))
    raw = (request.form.get("path") or "").strip().strip('"')
    if not raw or not Path(raw).expanduser().is_absolute():
        flash("Укажите полный путь к папке, например J:/Заказы"); return redirect(url_for("login"))
    new = Path(raw).expanduser().resolve()
    if new == STORAGE_ROOT: flash("Эта папка уже открыта"); return redirect(url_for("login"))
    try:
        new.mkdir(parents=True, exist_ok=True)
        t = new / ".write_test"; t.write_text("ok"); t.unlink()
    except OSError as e:
        flash(f"Нет доступа к папке: {e}"); return redirect(url_for("login"))
    db_file = new / "orders.db"
    if db_file.exists():
        try:
            with sqlite3.connect(db_file) as c: c.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        except sqlite3.Error as e:
            flash(f"Файл orders.db не читается: {e}"); return redirect(url_for("login"))
    try:
        st = load_settings(); st["STORAGE_ROOT"] = str(new); save_settings(st)
    except OSError as e:
        flash(f"Не удалось сохранить настройку: {e}"); return redirect(url_for("login"))
    try: set_storage_root(new)
    except sqlite3.Error as e:
        flash(f"Не удалось открыть базу: {e}"); return redirect(url_for("login"))
    flash(f"Хранилище: {new}" + ("" if db_file.exists() else ". Создайте менеджера"))
    return redirect(url_for("login"))


# ---------- сотрудники ----------
@app.route("/users")
@manager_only
def users():
    return render("users", rows=db().execute("SELECT * FROM users ORDER BY role, full_name").fetchall())

@app.route("/users/add", methods=["POST"])
@manager_only
def user_add():
    f = request.form; u = f["username"].strip()
    if not u or len(f["password"]) < 6 or f["role"] not in ROLES:
        flash("Логин обязателен, пароль не короче 6 символов")
    elif db().execute("SELECT 1 FROM users WHERE username=?", (u,)).fetchone():
        flash("Такой логин уже есть")
    else:
        db().execute("INSERT INTO users(username,full_name,password_hash,role) VALUES(?,?,?,?)",
            (u, f.get("full_name", "").strip() or u, generate_password_hash(f["password"]), f["role"]))
        db().commit(); flash(f"Сотрудник {u} добавлен")
    return redirect(url_for("users"))

@app.route("/users/<int:uid>/password", methods=["POST"])
@manager_only
def user_password(uid):
    p = request.form["password"]
    if len(p) < 6: flash("Пароль не короче 6 символов")
    else:
        db().execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(p), uid))
        db().commit(); flash("Пароль изменён")
    return redirect(url_for("users"))

@app.route("/users/<int:uid>/name", methods=["POST"])
def user_name(uid):
    if not g.user: return redirect(url_for("login"))
    if uid != g.user["id"] and g.user["role"] != "manager": abort(403)
    name = request.form.get("name", "").strip()
    if not name: flash("Имя не может быть пустым")
    else:
        old = db().execute("SELECT full_name FROM users WHERE id=?", (uid,)).fetchone()[0]
        db().execute("UPDATE users SET full_name=? WHERE id=?", (name, uid)); db().commit(); flash("Имя изменено")
        audit("rename", "user", uid, old, name)
    return redirect(request.referrer or url_for("users"))

@app.route("/users/<int:uid>/delete", methods=["POST"])
@manager_only
def user_delete(uid):
    managers = db().execute("SELECT COUNT(*) FROM users WHERE role='manager'").fetchone()[0]
    u = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(404)
    if uid == g.user["id"] or (u["role"] == "manager" and managers < 2):
        flash("Нельзя удалить себя или единственного менеджера")
    else:
        db().execute("UPDATE orders SET assignee_id=NULL WHERE assignee_id=?", (uid,))
        db().execute("DELETE FROM users WHERE id=?", (uid,)); db().commit(); flash("Сотрудник удалён")
    return redirect(url_for("users"))


# ---------- обновления ----------
FROZEN = getattr(sys, "frozen", False)           # True, если запущен собранный .exe
SELF = Path(sys.executable if FROZEN else __file__).resolve()
UPDATE_TMP, UPDATE_BAT = BASE / "update_tmp", BASE / "update.bat"
IS_URL = lambda x: bool(re.match(r"https?://", x))

def vtuple(v): return tuple(int(x) for x in re.findall(r"\d+", v or "0"))

def read_app_version(p):
    """Версия из исходника app.py (внутри собранного .exe её не прочитать)."""
    try: src = Path(p).read_text(encoding="utf-8-sig", errors="ignore")
    except OSError: return None
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', src, re.M)
    return m.group(1) if m else None

def load_meta(p):
    """version.json рядом с файлом обновления: версия и контрольные суммы."""
    p = Path(p); f = p if p.suffix.lower() == ".json" else p.parent / "version.json"
    if not f.is_file(): return None
    try: m = json.loads(f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e: raise ValueError(f"version.json не читается: {e}")
    if not isinstance(m, dict): raise ValueError("version.json повреждён")
    return m

def check_update_file(p, meta=None):
    """Проверка файла обновления: контрольная сумма обязательна, версия строго новее текущей,
    а версия внутри app.py должна совпадать с version.json. Возвращает версию файла."""
    p = Path(p)
    meta = meta if meta is not None else load_meta(p)
    if not meta: raise ValueError("нет version.json - нечем проверить контрольную сумму и версию")
    key = "exe" if p.suffix.lower() == ".exe" else "script"
    want = str(meta.get(key + "_sha256") or "").strip().lower()
    ver = str(meta.get("version") or "")
    if key == "script":
        inner = read_app_version(p)
        if not inner: raise ValueError("в файле нет APP_VERSION - это не app.py этой программы")
        if inner != ver: raise ValueError(f"версия в файле ({inner}) не совпадает с version.json ({ver})")
    if not re.fullmatch(r"\d+(\.\d+)*", ver): raise ValueError("в version.json не указана версия")
    if vtuple(ver) <= vtuple(APP_VERSION):
        raise ValueError(f"версия {ver} не новее текущей {APP_VERSION} - обновление не нужно")
    if not want: raise ValueError(f"в version.json нет поля {key}_sha256 - без контрольной суммы обновление не ставится")
    if hashlib.sha256(p.read_bytes()).hexdigest() != want:
        raise ValueError("контрольная сумма не совпала - файл повреждён или подменён")
    return ver

def check_update():
    """Читает version.json из UPDATE_SOURCE (адрес сайта или папка, в т.ч. сетевая)."""
    src = cfg("UPDATE_SOURCE", "")
    if not src: raise ValueError("в config.txt не задан UPDATE_SOURCE")
    if not IS_URL(src) and Path(src).is_dir(): src = str(Path(src) / "version.json")
    if IS_URL(src):
        from urllib.request import urlopen
        with urlopen(src, timeout=20) as r: m = json.loads(r.read().decode("utf-8-sig"))
    else: m = json.loads(Path(src).read_text(encoding="utf-8-sig"))
    v = str(m.get("version", "0"))
    return {"loc": src, "m": m, "version": v, "newer": vtuple(v) > vtuple(APP_VERSION), "notes": m.get("notes", "")}

def download_update(info):
    key = "exe" if FROZEN else "script"
    name = info["m"].get(key)
    if not name: raise ValueError(f"в version.json нет поля «{key}» для этого типа программы")
    UPDATE_TMP.mkdir(exist_ok=True); dest = UPDATE_TMP / ("OrdersPanel.new.exe" if FROZEN else "app.new.py")
    if IS_URL(info["loc"]):
        from urllib.parse import urljoin; from urllib.request import urlopen
        with urlopen(urljoin(info["loc"], name), timeout=120) as r, open(dest, "wb") as out: shutil.copyfileobj(r, out)
    else: shutil.copy(Path(info["loc"]).parent / name, dest)
    check_update_file(dest, info["m"])        # контрольная сумма и версия проверяются всегда
    return dest

def verify_update(p):
    data = p.read_bytes()
    if FROZEN:
        if data[:2] != b"MZ" or len(data) < 1_000_000: raise ValueError("это не программа .exe")
    else:
        src = data.decode("utf-8-sig"); compile(src, "app.py", "exec")
        if "APP_VERSION" not in src or "Flask(" not in src: raise ValueError("это не файл app.py этой программы")

def install_update(p, meta=None):
    check_update_file(p, meta)
    verify_update(p)
    bk = BASE / "backup"; bk.mkdir(exist_ok=True)       # копия текущей версии на случай отката
    shutil.copy2(SELF, bk / f"{SELF.stem}_v{APP_VERSION}_{datetime.now():%Y%m%d_%H%M%S}{SELF.suffix}")
    if FROZEN:                                          # exe нельзя заменить на ходу: меняет скрипт после выхода
        new = SELF.with_name("OrdersPanel.new.exe"); shutil.move(str(p), new)
        UPDATE_BAT.write_text("@echo off\r\nchcp 65001 >nul\r\nset \"_MEIPASS2=\"\r\nset \"_PYI_APPLICATION_HOME_DIR=\"\r\nset \"_PYI_ARCHIVE_FILE=\"\r\nset \"_PYI_PARENT_PROCESS_LEVEL=\"\r\nset \"_PYI_SPLASH_IPC=\"\r\nset PYINSTALLER_RESET_ENVIRONMENT=1\r\nset n=0\r\n:w\r\nset /a n+=1\r\nif %n% gtr 90 exit /b 1\r\n"
            f'timeout /t 1 >nul\r\nmove /Y "{new}" "{SELF}" >nul 2>&1\r\nif errorlevel 1 goto w\r\n'
            f'start "" "{SELF}"\r\ndel "%~f0"\r\n', encoding="utf-8")
    else:
        shutil.copy2(p, SELF); p.unlink(missing_ok=True)

RELAUNCH_BAT = BASE / "relaunch.bat"

def clean_env():
    """Окружение для новой копии программы: без служебных переменных PyInstaller (_MEIPASS2 и _PYI_*).
    Иначе новый exe может работать из временной папки _MEI старого и блокировать её удаление
    (окно «Failed to remove temporary directory»)."""
    env = {k: v for k, v in os.environ.items() if k != "_MEIPASS2" and not k.startswith("_PYI_")}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env

def do_restart(plain=False):
    """plain=True - просто перезапуск (смена настроек), иначе - после замены .exe через update.bat."""
    try:
        if FROZEN:
            if plain:     # даём старой копии полностью закрыться и убрать свою временную папку, потом запускаем новую
                RELAUNCH_BAT.write_text("@echo off\r\nchcp 65001 >nul\r\ntimeout /t 4 >nul\r\n"
                                        f'start "" "{SELF}"\r\ndel "%~f0"\r\n', encoding="utf-8")
                cmd = ["cmd", "/c", str(RELAUNCH_BAT)]
            else: cmd = ["cmd", "/c", str(UPDATE_BAT)]
            subprocess.Popen(cmd, creationflags=0x08000200, cwd=str(BASE), env=clean_env())
        else: subprocess.Popen([sys.executable, str(SELF)], cwd=str(BASE))
    finally: os._exit(0)

NOWIN = 0x08000000 if os.name == "nt" else 0
BUILD = {"state": "idle", "log": [], "error": ""}
BUILD_LOCK = threading.Lock()

def find_update_file():
    """Ищет в папке программы (и в подпапках update/updates) app.py с версией выше текущей."""
    found = []
    for d in (BASE / "update", BASE / "updates", BASE):
        if not d.is_dir(): continue
        for f in d.glob("*.py"):
            if f.resolve() == SELF or f.name in ("client.py", "make_update.py"): continue
            try: txt = f.read_text(encoding="utf-8-sig", errors="ignore")
            except OSError: continue
            m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', txt, re.M)
            if m and "Flask(" in txt and vtuple(m.group(1)) > vtuple(APP_VERSION):
                found.append((vtuple(m.group(1)), m.group(1), f))
    if not found: return None
    _, ver, path = max(found, key=lambda x: x[0])
    return {"path": path, "version": ver}

def safe_find():
    try: return find_update_file()
    except Exception: return None

def verify_source(p):
    src = p.read_bytes().decode("utf-8-sig"); compile(src, "app.py", "exec")
    if "APP_VERSION" not in src or "Flask(" not in src: raise ValueError("это не файл app.py этой программы")

def blog(msg):
    BUILD["log"].append(str(msg)); del BUILD["log"][:-400]
    try:
        with open(BASE / "build.log", "a", encoding="utf-8") as f: f.write(str(msg) + "\n")
    except OSError: pass

def run_cmd(cmd, cwd=None):
    blog("> " + " ".join(cmd))
    env = {k: v for k, v in os.environ.items() if k != "_MEIPASS2"}
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", env=env, creationflags=NOWIN)
    for line in p.stdout: blog(line.rstrip())
    return p.wait()

def find_python():
    """Python 3.8+ для сборки: через установщик py, затем python из PATH."""
    for c in (["py", "-3.12"], ["py", "-3.11"], ["py", "-3.10"], ["py", "-3.13"], ["py", "-3.9"], ["py", "-3.8"], ["python"]):
        try:
            r = subprocess.run(c + ["-c", "import sys;print(sys.version_info>=(3,8))"], capture_output=True,
                               text=True, timeout=30, creationflags=NOWIN)
            if r.returncode == 0 and r.stdout.strip() == "True": return c
        except (OSError, subprocess.SubprocessError): pass
    return None

def run_build(src):
    """Собирает новый OrdersPanel.exe из найденного app.py, ставит его и перезапускает программу."""
    work = BASE / "build_work"
    try:
        blog(f"Начинаю сборку из {src}")
        shutil.rmtree(work, ignore_errors=True); work.mkdir(parents=True)
        shutil.copy2(src, work / "app.py")
        py = find_python()
        if not py: raise RuntimeError("не найден Python 3.8+ для сборки. Установите Python 3.12 с python.org (галочка Add to PATH)")
        blog("Python: " + " ".join(py))
        if run_cmd(py + ["-c", "import flask, PyInstaller, PIL"]) != 0:
            blog("Устанавливаю flask и pyinstaller (нужен интернет)...")
            if run_cmd(py + ["-m", "pip", "install", "flask", "pyinstaller", "pillow"]) != 0:
                raise RuntimeError("не удалось установить flask и pyinstaller - проверьте интернет")
        has_wv = run_cmd(py + ["-c", "import webview"]) == 0
        if not has_wv:
            blog("Пробую установить pywebview для отдельного окна...")
            has_wv = run_cmd(py + ["-m", "pip", "install", "pywebview"]) == 0
        if run_cmd(py + ["-c", "import fitz"]) != 0:
            blog("Пробую установить PyMuPDF (миниатюры PDF, необязательно)..."); run_cmd(py + ["-m", "pip", "install", "pymupdf"])
        if run_cmd(py + ["-c", "import psd_tools"]) != 0:
            blog("Пробую установить psd-tools (разбор PSD, необязательно)..."); run_cmd(py + ["-m", "pip", "install", "psd-tools"])
        blog("Собираю exe (это может занять несколько минут)...")
        cmd = py + ["-m", "PyInstaller", "--noconfirm", "--onefile", "--name", "OrdersPanel", "--distpath", str(work / "dist"),
                    "--workpath", str(work / "build"), "--specpath", str(work)]
        if has_wv: cmd += ["--noconsole", "--collect-all", "webview"]
        else: blog("pywebview недоступен - программа будет открываться в браузере")
        if run_cmd(cmd + [str(work / "app.py")]) != 0: raise RuntimeError("PyInstaller завершился с ошибкой, подробности в build.log")
        exe = work / "dist" / "OrdersPanel.exe"
        if not exe.exists(): raise RuntimeError("сборка не создала OrdersPanel.exe")
        meta = {"version": read_app_version(src) or "", "exe": exe.name,
                "exe_sha256": hashlib.sha256(exe.read_bytes()).hexdigest()}
        (exe.parent / "version.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        blog("Сборка готова, устанавливаю...")
        install_update(exe, meta)
        BUILD.update(state="done"); blog("Готово. Программа перезапустится сама.")
        threading.Timer(4, do_restart).start()
    except Exception as e:
        BUILD.update(state="error", error=str(e)); blog("ОШИБКА: " + str(e))
    finally: shutil.rmtree(work, ignore_errors=True)

@app.route("/update/local", methods=["POST"])
@manager_only
def update_local():
    f = find_update_file()
    if not f: flash("Файл обновления в папке программы не найден"); return redirect(url_for("update_page"))
    try: verify_source(f["path"])
    except Exception as e: flash(f"Файл обновления не подходит: {e}"); return redirect(url_for("update_page"))
    if not FROZEN:                                       # запуск из исходников: сборка не нужна, просто заменяем app.py
        UPDATE_TMP.mkdir(exist_ok=True); tmp = UPDATE_TMP / "app.new.py"; shutil.copy2(f["path"], tmp)
        try: install_update(tmp, load_meta(f["path"]))
        except Exception as e: flash(f"Обновление не установлено: {e}"); return redirect(url_for("update_page"))
        threading.Timer(1.5, do_restart).start(); return update_view(done=True)
    with BUILD_LOCK:
        if BUILD["state"] != "running":
            BUILD.update(state="running", log=[], error="")
            threading.Thread(target=run_build, args=(f["path"],), daemon=True).start()
    return redirect(url_for("update_build_page"))

@app.route("/update/build")
@manager_only
def update_build_page(): return render("update_build")

@app.route("/update/build/status")
@manager_only
def update_build_status():
    from flask import jsonify
    return jsonify(state=BUILD["state"], log=BUILD["log"], error=BUILD["error"])

def update_view(**kw):
    return render("update", mode="exe" if FROZEN else "script", src=cfg("UPDATE_SOURCE", ""),
                  found=safe_find(), base_dir=BASE, **kw)

@app.route("/update")
@manager_only
def update_page(): return update_view()

@app.route("/update/check", methods=["POST"])
@manager_only
def update_check():
    try: return update_view(info=check_update())
    except Exception as e: flash(f"Не удалось проверить обновления: {e}"); return redirect(url_for("update_page"))

@app.route("/update/install", methods=["POST"])
@manager_only
def update_install():
    try:
        info = check_update(); install_update(download_update(info), info["m"])
    except Exception as e: flash(f"Обновление не установлено: {e}"); return redirect(url_for("update_page"))
    threading.Timer(1.5, do_restart).start(); return update_view(done=True)

@app.route("/update/upload", methods=["POST"])
@manager_only
def update_upload():
    f, mj, ext = request.files.get("file"), request.files.get("meta"), (".exe" if FROZEN else ".py")
    if not f or not f.filename.lower().endswith(ext):
        flash(f"Выберите файл обновления {ext}"); return redirect(url_for("update_page"))
    if not mj or not mj.filename.lower().endswith(".json"):
        flash("Выберите version.json из папки обновления: без него нельзя проверить контрольную сумму и версию")
        return redirect(url_for("update_page"))
    UPDATE_TMP.mkdir(exist_ok=True); p = UPDATE_TMP / ("upload" + ext); f.save(p)
    try:
        try: meta = json.loads(mj.read().decode("utf-8-sig"))
        except ValueError: raise ValueError("version.json не читается")
        if not isinstance(meta, dict): raise ValueError("version.json повреждён")
        install_update(p, meta)
    except Exception as e:
        p.unlink(missing_ok=True); flash(f"Обновление не установлено: {e}"); return redirect(url_for("update_page"))
    threading.Timer(1.5, do_restart).start(); return update_view(done=True)


# ---------- архив ----------
def iso_now(): return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def audit(action, entity, entity_id=None, old=None, new=None, note=None):
    try:
        u = getattr(g, "user", None)
        db().execute("INSERT INTO audit(at,user_id,username,action,entity,entity_id,old_value,new_value,note) VALUES(?,?,?,?,?,?,?,?,?)",
            (iso_now(), u["id"] if u else None, u["username"] if u else None, action, entity, entity_id,
             (str(old) if old is not None else None), (str(new) if new is not None else None), note))
        db().commit()
    except Exception:
        pass

def sync_notifications(u):
    """Создать/обновить уведомления о просроченных задачах и заказах для пользователя."""
    uid = u["id"]; mgr = u["role"] == "manager"
    today = date.today().isoformat()
    # просроченные задачи
    sql = ("SELECT t.id, t.title, t.due, t.order_id, o.title AS order_title FROM tasks t "
           "JOIN orders o ON o.id=t.order_id WHERE t.status NOT IN ('Выполнена','Отменена') "
           "AND t.due IS NOT NULL AND t.due<>''")
    params = []
    if not mgr:
        sql += " AND (t.assignee_id=? OR t.created_by=?)"; params += [uid, uid]
    for t in db().execute(sql, params).fetchall():
        try: d = date.fromisoformat(t["due"])
        except (TypeError, ValueError): continue
        if d >= date.today(): continue
        if not db().execute("SELECT 1 FROM notifications WHERE user_id=? AND kind='task_overdue' AND entity_id=?", (uid, t["id"])).fetchone():
            db().execute("INSERT INTO notifications(user_id,kind,entity,entity_id,title,body,link,created,read) VALUES(?,?,?,?,?,?,?,?,0)",
                (uid, "task_overdue", "task", t["id"], f"Просрочена задача: {t['title']}",
                 f"Заказ №{t['order_id']} {t['order_title']} · срок {t['due']}", f"/order/{t['order_id']}#sec-tasks", iso_now()))
    # просроченные заказы
    sql2 = "SELECT id, title, deadline FROM orders WHERE archived=0 AND status<>'Выполнен' AND deadline IS NOT NULL AND deadline<>''"
    params2 = []
    if not mgr:
        sql2 += " AND assignee_id=?"; params2 += [uid]
    for o in db().execute(sql2, params2).fetchall():
        try: d = date.fromisoformat(o["deadline"])
        except (TypeError, ValueError): continue
        if d >= date.today(): continue
        if not db().execute("SELECT 1 FROM notifications WHERE user_id=? AND kind='order_overdue' AND entity_id=?", (uid, o["id"])).fetchone():
            db().execute("INSERT INTO notifications(user_id,kind,entity,entity_id,title,body,link,created,read) VALUES(?,?,?,?,?,?,?,?,0)",
                (uid, "order_overdue", "order", o["id"], f"Просрочен срок заказа №{o['id']}: {o['title']}",
                 f"Срок сдачи {o['deadline']}", f"/order/{o['id']}", iso_now()))
    # очистка неактуальных
    db().execute("DELETE FROM notifications WHERE user_id=? AND kind='task_overdue' AND entity_id NOT IN "
                 "(SELECT id FROM tasks WHERE status NOT IN ('Выполнена','Отменена') AND due IS NOT NULL AND due<>'' AND due<?)", (uid, today))
    db().execute("DELETE FROM notifications WHERE user_id=? AND kind='order_overdue' AND entity_id NOT IN "
                 "(SELECT id FROM orders WHERE archived=0 AND status<>'Выполнен' AND deadline IS NOT NULL AND deadline<>'' AND deadline<?)", (uid, today))
    db().commit()

def parse_iso(v):
    try: return datetime.strptime(v, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError): return None

def fmt_dt(v):
    d = parse_iso(v); return d.strftime("%d.%m.%Y %H:%M") if d else "—"
app.jinja_env.filters["dt"] = fmt_dt

def touch(oid):
    db().execute("UPDATE orders SET updated_at=? WHERE id=?", (iso_now(), oid)); db().commit()

def kv_get(k, d=""):
    r = db().execute("SELECT value FROM kv WHERE key=?", (k,)).fetchone(); return r["value"] if r else d

def kv_set(k, v):
    db().execute("INSERT OR REPLACE INTO kv(key,value) VALUES(?,?)", (k, str(v))); db().commit()

def archive_settings():
    return {"enabled": kv_get("archive_enabled", "1") == "1", "days_done": int(kv_get("archive_days_done", "14")),
            "days_open": int(kv_get("archive_days_open", "14")), "wait_portfolio": kv_get("archive_wait_portfolio", "0") == "1",
            "root": kv_get("archive_root", "")}

def actor(): return g.user["full_name"] if getattr(g, "user", None) else "автоматически"

def log_archive(o, action, reason, note=""):
    db().execute("INSERT INTO archive_log(at,order_id,title,action,reason,who,note) VALUES(?,?,?,?,?,?,?)",
                 (iso_now(), o["id"], o["title"], action, reason, actor(), note)); db().commit()

def move_dir(src, dst):
    """Перенос папки: быстрое переименование на одном диске, иначе копия с проверкой и удаление оригинала."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists(): raise ValueError(f"папка {dst} уже существует")
    try: os.rename(src, dst); return
    except OSError: pass
    shutil.copytree(src, dst)
    stat = lambda d: (sum(1 for f in d.rglob("*") if f.is_file()), sum(f.stat().st_size for f in d.rglob("*") if f.is_file()))
    if stat(src) != stat(dst):
        shutil.rmtree(dst, ignore_errors=True); raise RuntimeError("копия не совпала с оригиналом, перенос отменён")
    shutil.rmtree(src, ignore_errors=True)

def archive_order(oid, reason="manual"):
    o = db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if not o: raise ValueError("заказ не найден")
    if o["archived"]: raise ValueError("заказ уже в архиве")
    stored = archive_settings()["root"] or "Архив"; root = resolve_root(stored)
    leaf, n = o["folder"], 2
    while (root / leaf).exists(): leaf, n = f"{o['folder']}__{n}", n + 1
    src = STORAGE_ROOT / o["folder"]
    if src.exists(): move_dir(src, root / leaf)
    db().execute("UPDATE orders SET archived=1, archived_at=?, archive_reason=?, archive_root=?, archive_folder=? WHERE id=?",
                 (iso_now(), reason, stored, leaf, oid)); db().commit()
    log_archive(o, "archive", reason)

def restore_order(oid):
    o = db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if not o or not o["archived"]: raise ValueError("заказ не в архиве")
    src, dst = order_base(o), STORAGE_ROOT / o["folder"]
    if dst.exists():
        if any(dst.iterdir()): raise ValueError(f"папка {dst} уже существует и не пуста, восстановление отменено")
        dst.rmdir()
    if src.exists(): move_dir(src, dst)
    db().execute("UPDATE orders SET archived=0, archived_at=NULL, archive_reason=NULL, archive_root=NULL, archive_folder=NULL, "
                 "updated_at=? WHERE id=?", (iso_now(), oid)); db().commit()
    log_archive(o, "restore", "manual")

def archive_candidates(st=None):
    """Заказы с рассчитанным сроком архивации (закреплённые и отключённые статусы пропускаются)."""
    st, now_ = st or archive_settings(), datetime.now()
    pf = {r[0]: r[1] for r in db().execute("SELECT order_id, COUNT(*) FROM files WHERE kind='portfolio' GROUP BY order_id")}
    out = []
    for o in db().execute("SELECT * FROM orders WHERE archived=0").fetchall():
        days = st["days_done"] if o["status"] == "Выполнен" else st["days_open"]
        if o["keep"] or days <= 0: continue
        due = (parse_iso(o["updated_at"]) or now_) + timedelta(days=days)
        wait = o["status"] == "Выполнен" and st["wait_portfolio"] and not pf.get(o["id"])
        out.append({"o": o, "due": due, "state": "wait" if wait else "ok", "ready": due <= now_ and not wait,
                    "days_left": (due.date() - now_.date()).days})
    return sorted(out, key=lambda c: c["due"])

def run_auto_archive(force=False):
    st = archive_settings()
    if not force:
        after = parse_iso(kv_get("archive_start_after"))
        if not st["enabled"] or (after and datetime.now() < after): return 0, []
    done, errs = 0, []
    for c in archive_candidates(st):
        if not c["ready"]: continue
        try: archive_order(c["o"]["id"], "auto"); done += 1
        except Exception as e: errs.append(f"№{c['o']['id']}: {e}")
    kv_set("archive_last_run", f"{iso_now()}|{done}|{len(errs)}")
    return done, errs

def start_archive_scheduler():
    def loop():
        time.sleep(30)
        while True:
            try:
                with app.app_context(): run_auto_archive()
            except Exception as e: print("Ошибка автоархивации:", e)
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True).start()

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

def back_to(default):
    from urllib.parse import urlparse
    ref = request.referrer or ""
    return redirect(ref if ref and urlparse(ref).netloc == request.host else default)

@app.route("/archive")
def archive_page():
    sync_all(4)
    mgr, tab = is_mgr(), request.args.get("tab", "archived")
    if tab not in ("archived", "soon", "settings") or (tab != "archived" and not mgr): tab = "archived"
    q, kw = request.args.get("q", "").strip().lower(), {}
    st = archive_settings()
    soon = [c for c in archive_candidates(st) if c["ready"] or c["days_left"] <= SOON_ARCHIVE_DAYS] if mgr else []
    if tab == "archived":
        where, args = ("o.archived=1", []) if mgr else ("o.archived=1 AND o.assignee_id=?", [g.user["id"]])
        rows = db().execute("SELECT o.*, (SELECT COUNT(*) FROM files f WHERE f.order_id=o.id) fn, "
            "(SELECT COALESCE(SUM(size),0) FROM files f WHERE f.order_id=o.id) fsize FROM orders o "
            f"WHERE {where} ORDER BY o.archived_at DESC, o.id DESC", args).fetchall()
        kw["rows"] = [r for r in rows if not q or q in f"{r['title']} {r['client'] or ''}".lower()]
    elif tab == "settings":
        lr = kv_get("archive_last_run", "").split("|")
        kw.update(default_root=resolve_root("Архив"), eff_root=resolve_root(st["root"] or "Архив"), last=lr if len(lr) == 3 else None,
                  log=db().execute("SELECT * FROM archive_log ORDER BY id DESC LIMIT 30").fetchall())
    return render("archive", tab=tab, q=q, soon=soon, st=st, **kw)

@app.route("/archive/settings", methods=["POST"])
@manager_only
def archive_settings_save():
    f, back = request.form, redirect(url_for("archive_page", tab="settings"))
    try:
        dd, do = int(f.get("days_done", "0")), int(f.get("days_open", "0"))
        if not (0 <= dd <= 3650 and 0 <= do <= 3650): raise ValueError
    except ValueError: flash("Дни - число от 0 до 3650"); return back
    root, stored = f.get("root", "").strip().strip('"'), ""
    if root:
        p = Path(root).expanduser()
        if not p.is_absolute(): flash("Папка архива: укажите полный путь"); return back
        p = p.resolve()
        if p == STORAGE_ROOT: flash("Папка архива не может совпадать с папкой хранилища"); return back
        try: p.mkdir(parents=True, exist_ok=True); t = p / ".write_test"; t.write_text("ok"); t.unlink()
        except OSError as e: flash(f"Нет доступа к папке архива: {e}"); return back
        try: stored = str(p.relative_to(STORAGE_ROOT))
        except ValueError: stored = str(p)
        if stored == "Архив": stored = ""
    kv_set("archive_enabled", "1" if f.get("enabled") else "0"); kv_set("archive_days_done", dd); kv_set("archive_days_open", do)
    kv_set("archive_wait_portfolio", "1" if f.get("wait_portfolio") else "0"); kv_set("archive_root", stored)
    flash("Настройки архива сохранены"); return back

@app.route("/archive/run", methods=["POST"])
@manager_only
def archive_run():
    done, errs = run_auto_archive(force=True)
    flash(f"Архивация выполнена: отправлено в архив заказов - {done}" + (f". Ошибки: {'; '.join(errs)}" if errs else ""))
    return redirect(url_for("archive_page", tab="settings"))

@app.route("/archive/bulk", methods=["POST"])
def archive_bulk():
    action, ok, errs = request.form.get("action"), 0, []
    ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
    if not ids: flash("Ничего не выбрано"); return back_to(url_for("archive_page"))
    for oid in ids:
        try:
            get_order(oid)                                # проверка доступа (исполнитель - только свои заказы)
            if action == "restore": restore_order(oid)
            elif action == "archive" and is_mgr(): archive_order(oid)
            elif action == "pack" and is_mgr():
                oo = get_order(oid)
                if not oo["archived"]: raise ValueError("заказ не в архиве")
                pk, zp, er = pack_order(oo); errs += [f"№{oid}: {x}" for x in er]; ok += pk
            else: raise ValueError("действие недоступно")
            if action != "pack": ok += 1
        except Exception as e: errs.append(f"№{oid}: {e}")
    flash({"restore": "Восстановлено", "pack": "Сжато файлов (исходники удалены)"}.get(action, "Отправлено в архив") + f": {ok}" + (f". Ошибки: {'; '.join(errs)}" if errs else ""))
    return back_to(url_for("archive_page"))

@app.route("/order/<int:oid>/archive", methods=["POST"])
@manager_only
def order_archive(oid):
    get_order(oid)
    try: archive_order(oid); flash(f"Заказ №{oid} отправлен в архив. Восстановить его можно в разделе «Архив».")
    except Exception as e: flash(f"Не удалось архивировать: {e}")
    return back_to(url_for("order", oid=oid))

@app.route("/order/<int:oid>/restore", methods=["POST"])
def order_restore(oid):
    get_order(oid)
    try: restore_order(oid); flash(f"Заказ №{oid} восстановлен: файлы снова в папке заказа.")
    except Exception as e: flash(f"Не удалось восстановить: {e}")
    return back_to(url_for("order", oid=oid))

@app.route("/order/<int:oid>/keep", methods=["POST"])
@manager_only
def order_keep(oid):
    o = get_order(oid)
    db().execute("UPDATE orders SET keep=? WHERE id=?", (0 if o["keep"] else 1, oid)); db().commit()
    flash("Закрепление снято" if o["keep"] else "Заказ закреплён: автоматически архивироваться не будет")
    return back_to(url_for("order", oid=oid))


# ---------- ИИ-агент: сбор портфолио по образцу ----------
AGENT_DIR = "Агент"
AGENT_MODELS = ("claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5", "claude-fable-5-2")
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}

def agent_key(): return os.environ.get("ANTHROPIC_API_KEY") or load_settings().get("ANTHROPIC_API_KEY", "")
def mask_key(k): return "•" * 8 + k[-4:] if len(k) > 8 else "•" * len(k)

def agent_cfg():
    return {"model": kv_get("agent_model", AGENT_MODELS[0]), "brand": kv_get("agent_brand", ""), "brief": kv_get("agent_brief", ""),
            "max_pages": int(kv_get("agent_max_pages", "3")), "max_images": int(kv_get("agent_max_images", "10")),
            "long_side": int(kv_get("agent_long_side", "2000"))}

def claude_call(system, content, tool=None, max_tokens=4096, timeout=240):
    """Запрос к Claude API (Messages). С tool возвращает структурированный ввод инструмента. -> (результат, (токены_вх, токены_исх))"""
    key = agent_key()
    if not key: raise RuntimeError("не задан ключ API: раздел «ИИ-агент» → Подключение")
    body = {"model": agent_cfg()["model"], "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": content}]}
    if tool: body["tools"] = [tool]; body["tool_choice"] = {"type": "tool", "name": tool["name"]}
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError, URLError
    req = Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode("utf-8"), method="POST",
                  headers={"content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"})
    try:
        with urlopen(req, timeout=timeout) as r: data = json.loads(r.read().decode("utf-8"))
    except HTTPError as e:
        try: msg = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
        except Exception: msg = ""
        raise RuntimeError(f"API вернул ошибку {e.code}: {msg or e.reason}")
    except URLError as e: raise RuntimeError(f"нет связи с api.anthropic.com: {e.reason}")
    use = data.get("usage", {}); usage = (use.get("input_tokens", 0), use.get("output_tokens", 0))
    blocks = data.get("content", [])
    for b in blocks:
        if tool and b.get("type") == "tool_use": return b["input"], usage
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    if tool: raise RuntimeError("модель не вернула структурированный ответ" + (f": {text[:200]}" if text else ""))
    return text, usage

def pil():
    try: from PIL import Image, ImageOps, ImageDraw, ImageFont
    except ImportError: raise RuntimeError("не установлена библиотека Pillow (pip install pillow); пересоберите программу через build_exe.bat")
    return Image, ImageOps, ImageDraw, ImageFont

def load_img(path):
    Image, ImageOps, _, _ = pil()
    im = ImageOps.exif_transpose(Image.open(path))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA"); bg = Image.new("RGB", im.size, "white"); bg.paste(im, mask=im.split()[-1]); return bg
    return im.convert("RGB")

def img_block(im, side=1280):
    import base64, io
    im = im.copy(); im.thumbnail((side, side)); buf = io.BytesIO(); im.save(buf, "JPEG", quality=82)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}}

def measured_palette(im, n=5):
    sm = im.copy(); sm.thumbnail((96, 96)); q = sm.quantize(colors=n)
    pal = q.getpalette()[: n * 3]
    return ["#%02x%02x%02x" % tuple(pal[i * 3:i * 3 + 3]) for _, i in sorted(q.getcolors(), reverse=True)]

def bg_run(fn, *args):
    def run():
        with app.app_context(): fn(*args)
    threading.Thread(target=run, daemon=True).start()

def sample_path(s): return STORAGE_ROOT / AGENT_DIR / "образцы" / s["filename"]

STYLE_SYSTEM = ("Ты — арт-директор. Тебе показывают образец портфолио. Опиши его стиль настолько точно и конкретно, чтобы другой дизайнер "
                "воспроизвёл такой же стиль для нового заказа, не видя образца. Цвета указывай в HEX. Ответ дай вызовом инструмента save_style. Пиши по-русски.")
STYLE_TOOL = {"name": "save_style", "description": "Сохранить стилевой профиль образца портфолио", "input_schema": {"type": "object", "properties": {
    "summary": {"type": "string", "description": "2-4 предложения: общее впечатление и ключевые черты стиля"},
    "background": {"type": "string"}, "text_color": {"type": "string"}, "accent": {"type": "string"},
    "palette": {"type": "array", "items": {"type": "string"}},
    "layout": {"type": "string", "description": "сетка, поля, число и расположение изображений, композиция"},
    "typography": {"type": "string", "description": "шрифты (гротеск/антиква), жирность, регистр, размеры по иерархии"},
    "text_structure": {"type": "string", "description": "какие текстовые блоки есть и где расположены"},
    "image_treatment": {"type": "string", "description": "скругления, рамки, тени, подложки, отступы, кадрирование"},
    "tone": {"type": "string"}, "rules": {"type": "array", "items": {"type": "string"}, "description": "конкретные правила, как повторить стиль"}},
    "required": ["summary", "palette", "layout", "typography", "text_structure", "image_treatment", "rules"]}}

def study_sample(sid):
    s = db().execute("SELECT * FROM agent_samples WHERE id=?", (sid,)).fetchone()
    try:
        im = load_img(sample_path(s)); meas = measured_palette(im)
        db().execute("UPDATE agent_samples SET measured=?, width=?, height=?, status='studying', error=NULL WHERE id=?",
                     (json.dumps(meas), im.width, im.height, sid)); db().commit()
        text = (f"Образец портфолио, размер {im.width}x{im.height}px. Доминирующие цвета (измерены программой): {', '.join(meas)}. "
                "Изучи его и сохрани стилевой профиль: сетка, поля, расположение изображений, иерархия и шрифты текста, цвета в HEX, "
                "скругления, рамки, тени, подложки, тон текста.")
        prof, _ = claude_call(STYLE_SYSTEM, [{"type": "text", "text": text}, img_block(im, 1568)], STYLE_TOOL, 2500)
        db().execute("UPDATE agent_samples SET style=?, status='ready', error=NULL WHERE id=?", (json.dumps(prof, ensure_ascii=False), sid))
    except Exception as e:
        db().execute("UPDATE agent_samples SET status='error', error=? WHERE id=?", (str(e)[:500], sid))
    db().commit()

# --- отрисовка макета (Pillow) ---
FONT_FILES = {
    ("sans", False): ["segoeui.ttf", "arial.ttf", "calibri.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf"],
    ("sans", True): ["segoeuib.ttf", "arialbd.ttf", "calibrib.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "Arial Bold.ttf"],
    ("serif", False): ["georgia.ttf", "times.ttf", "cambria.ttc", "DejaVuSerif.ttf", "LiberationSerif-Regular.ttf", "Times New Roman.ttf"],
    ("serif", True): ["georgiab.ttf", "timesbd.ttf", "DejaVuSerif-Bold.ttf", "LiberationSerif-Bold.ttf", "Times New Roman Bold.ttf"]}
FONT_DIRS = ["C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/truetype/liberation", "/Library/Fonts",
             "/System/Library/Fonts/Supplemental", "/usr/share/fonts/truetype/msttcorefonts"]
_FONTS = {}

def get_font(kind, bold, size):
    key = (kind, bold, size)
    if key in _FONTS: return _FONTS[key]
    _, _, _, ImageFont = pil()
    custom = STORAGE_ROOT / AGENT_DIR / "шрифты" / f"{kind}{'-bold' if bold else ''}.ttf"   # свои шрифты: sans.ttf, serif.ttf, ...
    names = FONT_FILES.get((kind, bold), []) + FONT_FILES[("sans", bold)]
    paths = [custom] + [Path(d) / n for n in names for d in FONT_DIRS]
    font = None
    for p in paths:
        if p.exists():
            try: font = ImageFont.truetype(str(p), size); break
            except OSError: pass
    if font is None:
        try: font = ImageFont.load_default(size)
        except TypeError: font = ImageFont.load_default()
    _FONTS[key] = font; return font

def parse_color(c, default=(0, 0, 0)):
    c = str(c or "").strip().lstrip("#")
    if len(c) == 3: c = "".join(ch * 2 for ch in c)
    try: return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError: return default

def num(v, lo, hi, d):
    try: return max(lo, min(hi, float(v)))
    except (TypeError, ValueError): return d

def wrap_text(text, font, width):
    lines = []
    for para in text.split("\n"):
        cur = ""
        for wd in para.split():
            test = (cur + " " + wd).strip()
            if not cur or font.getlength(test) <= width: cur = test
            else: lines.append(cur); cur = wd
        lines.append(cur)
    return lines

def draw_text(canvas, el, box):
    Image, _, ImageDraw, _ = pil()
    text = str(el.get("text", "")).strip()
    if not text: return
    if el.get("uppercase"): text = text.upper()
    x, y, w, h = box[0], box[1], box[2] - box[0], box[3] - box[1]
    size = max(8, int(num(el.get("size"), 0.005, 0.3, 0.03) * canvas.height))
    bold, kind = el.get("weight") == "bold", "serif" if el.get("font") == "serif" else "sans"
    lh, align = num(el.get("line_height"), 1.0, 2.2, 1.25), el.get("align") if el.get("align") in ("left", "center", "right") else "left"
    for _ in range(16):                                   # уменьшаем шрифт, пока текст не влезет в блок
        font = get_font(kind, bold, size); lines = wrap_text(text, font, w); total = int(len(lines) * size * lh)
        if total <= h * 1.03 or size <= 10: break
        size = int(size * 0.92)
    op = int(255 * num(el.get("opacity"), 0, 1, 1))
    mask = Image.new("L", (int(w) + 2, int(total + size)), 0); md = ImageDraw.Draw(mask)
    for i, line in enumerate(lines):
        lw = font.getlength(line); dx = 0 if align == "left" else (w - lw) / 2 if align == "center" else w - lw
        md.text((dx, i * size * lh), line, font=font, fill=op)
    dy = {"middle": (h - total) / 2, "bottom": h - total}.get(el.get("valign"), 0)
    canvas.paste(Image.new("RGB", mask.size, parse_color(el.get("color"))), (int(x), int(y + max(dy, 0))), mask)

def draw_rect(canvas, el, box):
    Image, _, ImageDraw, _ = pil()
    w, h = box[2] - box[0], box[3] - box[1]
    region = canvas.crop(box).convert("RGBA"); layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    col = parse_color(el.get("fill"), (0, 0, 0)) + (int(255 * num(el.get("opacity"), 0, 1, 1)),)
    r = int(num(el.get("radius"), 0, 0.5, 0) * min(w, h)); d = ImageDraw.Draw(layer)
    if r > 0: d.rounded_rectangle((0, 0, w - 1, h - 1), r, fill=col)
    else: d.rectangle((0, 0, w, h), fill=col)
    canvas.paste(Image.alpha_composite(region, layer).convert("RGB"), (box[0], box[1]))

def place_image(canvas, im, el, box):
    Image, ImageOps, ImageDraw, _ = pil()
    lanczos = getattr(Image, "Resampling", Image).LANCZOS
    bw, bh = box[2] - box[0], box[3] - box[1]
    if el.get("fit") == "contain":
        k = min(bw / im.width, bh / im.height); nw, nh = max(1, int(im.width * k)), max(1, int(im.height * k))
        piece, ox, oy = im.resize((nw, nh), lanczos), box[0] + (bw - nw) // 2, box[1] + (bh - nh) // 2
    else:
        piece, ox, oy = ImageOps.fit(im, (bw, bh), lanczos), box[0], box[1]
    r, mask = int(num(el.get("radius"), 0, 0.5, 0) * min(piece.size)), None
    if r > 0:
        mask = Image.new("L", piece.size, 0); ImageDraw.Draw(mask).rounded_rectangle((0, 0, piece.width - 1, piece.height - 1), r, fill=255)
    canvas.paste(piece, (ox, oy), mask)

def render_page(page, imgs, W, H, log):
    Image, _, _, _ = pil()
    canvas = Image.new("RGB", (W, H), parse_color(page.get("background"), (255, 255, 255)))
    for el in (page.get("elements") or [])[:80]:         # порядок в списке = порядок слоёв
        x, y = num(el.get("x"), -0.5, 1.5, 0) * W, num(el.get("y"), -0.5, 1.5, 0) * H
        w, h = num(el.get("w"), 0, 2, 0) * W, num(el.get("h"), 0, 2, 0) * H
        if w < 2 or h < 2: continue
        box = (int(x), int(y), int(x + w), int(y + h)); t = el.get("type")
        if t == "image":
            im = imgs.get(el.get("src"))
            if im is None: log(f"пропущено: нет изображения «{el.get('src')}»"); continue
            place_image(canvas, im, el, box)
        elif t == "rect": draw_rect(canvas, el, box)
        elif t == "text": draw_text(canvas, el, box)
    return canvas

def canvas_size(sample, long_side):
    w, h = (sample["width"], sample["height"]) if sample is not None and sample["width"] else (4, 5)
    k = long_side / max(w, h); return max(200, int(w * k)), max(200, int(h * k))

# --- сборка портфолио ---
BUILD_SYSTEM = (
    "Ты — арт-директор и дизайнер портфолио. Тебе дают образец портфолио студии (изображение и его стилевой профиль), данные заказа и "
    "изображения материалов. Спроектируй страницы портфолио для этого заказа строго в стиле образца: композиция и сетка, поля, цвета, "
    "типографика, обработка изображений, тон текста. Если образца нет — сделай аккуратный современный макет.\n"
    "Ответ — только вызов инструмента build_portfolio.\n"
    "Правила: координаты и размеры — доли страницы (0..1), начало слева сверху; порядок элементов в списке = порядок слоёв (первые снизу). "
    "Размер шрифта size — доля высоты страницы. Используй только предоставленные изображения по их id. Тексты — по-русски (если не просили иначе), "
    "короткие и по делу; не выдумывай факты, цифры, названия и отзывы: бери только из данных заказа и материалов. "
    "Элементы не должны выходить за страницу и перекрывать друг друга (кроме подложек и декора). Обеспечь читаемый контраст текста.")
BUILD_TOOL = {"name": "build_portfolio", "description": "Макет страниц портфолио", "input_schema": {"type": "object", "properties": {
    "comment": {"type": "string", "description": "1-3 предложения: что сделано и какие решения приняты"},
    "pages": {"type": "array", "items": {"type": "object", "properties": {
        "background": {"type": "string", "description": "HEX-цвет фона страницы"},
        "elements": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string", "enum": ["image", "text", "rect"]},
            "x": {"type": "number"}, "y": {"type": "number"}, "w": {"type": "number"}, "h": {"type": "number"},
            "src": {"type": "string", "description": "id изображения, например img1"},
            "fit": {"type": "string", "enum": ["cover", "contain"]},
            "radius": {"type": "number", "description": "скругление, доля меньшей стороны 0..0.5"},
            "fill": {"type": "string"}, "opacity": {"type": "number"},
            "text": {"type": "string"}, "size": {"type": "number"}, "color": {"type": "string"},
            "weight": {"type": "string", "enum": ["regular", "bold"]}, "font": {"type": "string", "enum": ["sans", "serif"]},
            "align": {"type": "string", "enum": ["left", "center", "right"]}, "valign": {"type": "string", "enum": ["top", "middle", "bottom"]},
            "line_height": {"type": "number"}, "uppercase": {"type": "boolean"}},
            "required": ["type", "x", "y", "w", "h"]}}},
        "required": ["background", "elements"]}}},
    "required": ["pages"]}}

def gather_sources(o, opts, limit):
    kinds = [("source", "исходник для портфолио")] + ([("result", "готовая работа")] if opts.get("use_results") else []) \
            + ([("material", "материал заказа")] if opts.get("use_materials") else [])
    images, texts = [], []
    for kind, label in kinds:
        d = kind_dir(o, kind)
        for r in db().execute("SELECT name FROM files WHERE order_id=? AND kind=? ORDER BY id", (o["id"], kind)):
            p = d / r["name"]
            if not p.exists(): continue
            if p.suffix.lower() in IMG_EXT: images.append((label, p))
            elif p.suffix.lower() in (".txt", ".md") and kind == "source" and len(texts) < 3:
                texts.append((p.name, p.read_text(encoding="utf-8", errors="ignore")[:3000]))
    return images[:limit], texts

def agent_worker(run_id):
    r = db().execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
    def step(t, status="running"): db().execute("UPDATE agent_runs SET status=?, step=? WHERE id=?", (status, t, run_id)); db().commit()
    try:
        o, cf, opts = db().execute("SELECT * FROM orders WHERE id=?", (r["order_id"],)).fetchone(), agent_cfg(), json.loads(r["opts"] or "{}")
        sample = db().execute("SELECT * FROM agent_samples WHERE id=?", (r["sample_id"],)).fetchone() if r["sample_id"] else None
        step("Читаю материалы заказа...")
        items, texts = gather_sources(o, opts, cf["max_images"])
        if not items: raise RuntimeError("нет изображений: загрузите фото в блок «Исходники для портфолио» (или отметьте «Готовые работы»)")
        W, H = canvas_size(sample, cf["long_side"])
        head = [f"Заказ №{o['id']}: {o['title']}", f"Клиент: {o['client'] or 'не указан'}", f"Статус: {o['status']}",
                f"Описание и требования заказа:\n{o['description'] or '(не заполнено)'}",
                f"Размер страницы: {W}x{H}px (пропорции {W / H:.3f}). Чтобы элемент был квадратным, h = w * {W / H:.3f}. "
                f"Размер шрифта size — доля высоты страницы (0.02 мелкий текст, 0.05 заголовок). Максимум страниц: {cf['max_pages']}."]
        if cf["brand"]: head.append(f"Подпись/студия, которую нужно указать в портфолио: {cf['brand']}")
        if cf["brief"]: head.append(f"Общие указания студии:\n{cf['brief']}")
        if r["note"]: head.append(f"Пожелания к этому портфолио:\n{r['note']}")
        content = [{"type": "text", "text": "\n\n".join(head)}]
        if sample is not None:
            content.append({"type": "text", "text": f"ОБРАЗЕЦ СТИЛЯ «{sample['name']}». Стилевой профиль (JSON):\n{sample['style'] or '(не изучен)'}"
                                                    + (f"\nЗаметки владельца образца: {sample['notes']}" if sample["notes"] else "")})
            content.append(img_block(load_img(sample_path(sample)), 1568))
        if r["parent_id"]:
            par = db().execute("SELECT * FROM agent_runs WHERE id=?", (r["parent_id"],)).fetchone()
            content.append({"type": "text", "text": "ДОРАБОТКА. Предыдущий макет (JSON):\n" + (par["spec"] or "") + "\nВнеси правки по пожеланиям выше и верни полный обновлённый макет."})
            for n, fid in enumerate(json.loads(par["outputs"] or "[]")[:3], 1):
                f = db().execute("SELECT name FROM files WHERE id=?", (fid,)).fetchone()
                if f and (kind_dir(o, "portfolio") / f["name"]).exists():
                    content += [{"type": "text", "text": f"Предыдущий результат, страница {n}:"}, img_block(load_img(kind_dir(o, "portfolio") / f["name"]), 1100)]
        imgs = {}
        for n, (label, p) in enumerate(items, 1):
            im = load_img(p); imgs[f"img{n}"] = im
            content += [{"type": "text", "text": f"img{n} — {label}, файл «{p.name}», {im.width}x{im.height}px (пропорции {im.width / im.height:.2f})"}, img_block(im)]
        for name, t in texts: content.append({"type": "text", "text": f"Текстовый материал «{name}»:\n{t}"})
        step("Агент изучает материалы и проектирует макет...")
        spec, use = claude_call(BUILD_SYSTEM, content, BUILD_TOOL, 8000)
        if not spec.get("pages"): raise RuntimeError("агент не вернул ни одной страницы")
        step("Рисую страницы...")
        out_dir, logs, ids = kind_dir(o, "portfolio"), [], []
        for i, page in enumerate(spec["pages"][:cf["max_pages"]], 1):
            path = unique_path(out_dir, f"Портфолио_{clean(o['title'], 30)}_{i}.jpg")
            render_page(page, imgs, W, H, logs.append).save(path, "JPEG", quality=93, optimize=True)
            cur = db().execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                               (o["id"], "portfolio", path.name, path.stat().st_size, now())); ids.append(cur.lastrowid)
        db().commit(); touch(o["id"])
        comment = (spec.get("comment") or "") + (f" ({'; '.join(logs)})" if logs else "")
        db().execute("UPDATE agent_runs SET status='done', step='Готово', spec=?, outputs=?, comment=?, tokens_in=?, tokens_out=? WHERE id=?",
                     (json.dumps(spec, ensure_ascii=False), json.dumps(ids), comment, use[0], use[1], run_id))
    except Exception as e:
        db().execute("UPDATE agent_runs SET status='error', error=?, step='Ошибка' WHERE id=?", (str(e)[:600], run_id))
    db().commit()

def agent_panel(o):
    samples = db().execute("SELECT id, name, status, active FROM agent_samples ORDER BY active DESC, id").fetchall()
    exist = {x[0] for x in db().execute("SELECT id FROM files WHERE order_id=?", (o["id"],))}
    runs = [dict(r, ids=[i for i in json.loads(r["outputs"] or "[]") if i in exist])
            for r in db().execute("SELECT * FROM agent_runs WHERE order_id=? ORDER BY id DESC LIMIT 8", (o["id"],))]
    return {"ready": bool(agent_key()), "samples": samples, "runs": runs, "active": any(r["status"] in ("queued", "running") for r in runs)}

def start_run(o, sample_id, note, opts, parent_id=None):
    if db().execute("SELECT 1 FROM agent_runs WHERE order_id=? AND status IN ('queued','running')", (o["id"],)).fetchone():
        raise ValueError("для этого заказа агент уже работает")
    cur = db().execute("INSERT INTO agent_runs(order_id,created,status,step,sample_id,note,who,parent_id,opts) VALUES(?,?,?,?,?,?,?,?,?)",
                       (o["id"], iso_now(), "queued", "В очереди...", sample_id, note, actor(), parent_id, json.dumps(opts)))
    db().commit(); bg_run(agent_worker, cur.lastrowid)

def agent_guard(oid):
    o = get_order(oid)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return o, False
    if not agent_key(): flash("Агент не подключён: нужен ключ API (раздел «ИИ-агент»)."); return o, False
    return o, True

@app.route("/order/<int:oid>/agent/run", methods=["POST"])
def agent_run(oid):
    o, ok = agent_guard(oid); back = redirect(url_for("order", oid=oid) + "#agent")
    if not ok: return back
    f = request.form
    sid = int(f["sample_id"]) if f.get("sample_id", "").isdigit() else None
    try: start_run(o, sid, f.get("note", "").strip(), {"use_results": bool(f.get("use_results")), "use_materials": bool(f.get("use_materials"))})
    except ValueError as e: flash(str(e))
    return back

@app.route("/order/<int:oid>/agent/refine/<int:rid>", methods=["POST"])
def agent_refine(oid, rid):
    o, ok = agent_guard(oid); back = redirect(url_for("order", oid=oid) + "#agent")
    par = db().execute("SELECT * FROM agent_runs WHERE id=? AND order_id=?", (rid, oid)).fetchone()
    if not ok or not par: return back
    note = request.form.get("note", "").strip()
    if not note: flash("Напишите, что нужно поправить"); return back
    try: start_run(o, par["sample_id"], note, json.loads(par["opts"] or "{}"), rid)
    except ValueError as e: flash(str(e))
    return back

@app.route("/order/<int:oid>/agent/delete/<int:rid>", methods=["POST"])
def agent_run_delete(oid, rid):
    o = get_order(oid); run = db().execute("SELECT * FROM agent_runs WHERE id=? AND order_id=?", (rid, oid)).fetchone()
    if o["archived"] or not run or run["status"] in ("queued", "running"): return redirect(url_for("order", oid=oid) + "#agent")
    for fid in json.loads(run["outputs"] or "[]"):          # убираем и сами файлы из папки портфолио
        f = db().execute("SELECT name FROM files WHERE id=?", (fid,)).fetchone()
        if f: (kind_dir(o, "portfolio") / f["name"]).unlink(missing_ok=True); db().execute("DELETE FROM files WHERE id=?", (fid,))
    db().execute("DELETE FROM agent_runs WHERE id=?", (rid,)); db().commit(); touch(oid)
    flash("Результат агента удалён вместе с файлами из портфолио"); return redirect(url_for("order", oid=oid) + "#agent")

@app.route("/order/<int:oid>/agent/status")
def agent_status(oid):
    from flask import jsonify
    get_order(oid)
    r = db().execute("SELECT status, step FROM agent_runs WHERE order_id=? AND status IN ('queued','running') ORDER BY id DESC", (oid,)).fetchone()
    return jsonify(active=bool(r), step=r["step"] if r else "")

# --- настройки агента (менеджер) ---
@app.route("/agent")
@manager_only
def agent_page():
    labels = {"ready": "изучен", "studying": "изучается…", "error": "ошибка", "new": "не изучен"}
    samples = []
    for r in db().execute("SELECT * FROM agent_samples ORDER BY active DESC, id"):
        prof = json.loads(r["style"]) if r["style"] else None
        if prof: prof["palette"] = [c for c in prof.get("palette", []) if re.fullmatch(r"#[0-9a-fA-F]{3,8}", str(c))][:10]
        meas = [c for c in json.loads(r["measured"] or "[]") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c))]
        samples.append(dict(r, profile=prof, label=labels.get(r["status"], r["status"]), measured_list=meas))
    key = agent_key()
    try: import PIL; has_pil = True
    except ImportError: has_pil = False
    runs = db().execute("SELECT COUNT(*), COALESCE(SUM(tokens_in),0), COALESCE(SUM(tokens_out),0) FROM agent_runs WHERE status='done'").fetchone()
    return render("agent", ag=agent_cfg(), key_mask=mask_key(key) if key else "", key_env=bool(os.environ.get("ANTHROPIC_API_KEY")),
                  samples=samples, models=AGENT_MODELS, studying=any(x["status"] == "studying" for x in samples), has_pil=has_pil,
                  usage={"runs": runs[0], "tin": runs[1], "tout": runs[2]})

@app.route("/agent/settings", methods=["POST"])
@manager_only
def agent_settings_save():
    f, back = request.form, redirect(url_for("agent_page"))
    model = f.get("model", "").strip()
    if not re.fullmatch(r"[\w.\-]{3,60}", model): flash("Название модели указано неверно"); return back
    try:
        mp, mi, ls = int(f.get("max_pages", "3")), int(f.get("max_images", "10")), int(f.get("long_side", "2000"))
        if not (1 <= mp <= 8 and 1 <= mi <= 20 and 800 <= ls <= 4000): raise ValueError
    except ValueError: flash("Проверьте числа: страниц 1–8, изображений 1–20, размер 800–4000 px"); return back
    st, key = load_settings(), f.get("api_key", "").strip()
    if f.get("clear_key"): st.pop("ANTHROPIC_API_KEY", None)
    elif key: st["ANTHROPIC_API_KEY"] = key
    try: save_settings(st)
    except OSError as e: flash(f"Не удалось сохранить ключ: {e}"); return back
    kv_set("agent_model", model); kv_set("agent_brand", f.get("brand", "").strip()); kv_set("agent_brief", f.get("brief", "").strip())
    kv_set("agent_max_pages", mp); kv_set("agent_max_images", mi); kv_set("agent_long_side", ls)
    flash("Настройки агента сохранены"); return back

@app.route("/agent/test", methods=["POST"])
@manager_only
def agent_test():
    try:
        text, use = claude_call("Ты помощник. Отвечай коротко.", [{"type": "text", "text": "Ответь одним словом: работает"}], max_tokens=20, timeout=60)
        flash(f"Подключение работает (модель {agent_cfg()['model']}): «{text.strip()[:40]}»")
    except Exception as e: flash(f"Подключение не удалось: {e}")
    return redirect(url_for("agent_page"))

@app.route("/agent/sample/upload", methods=["POST"])
@manager_only
def agent_sample_upload():
    f, back = request.files.get("file"), redirect(url_for("agent_page"))
    if not f or not f.filename: flash("Выберите файл образца"); return back
    if Path(f.filename).suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"): flash("Образец должен быть изображением JPG (также PNG, WEBP)"); return back
    d = STORAGE_ROOT / AGENT_DIR / "образцы"; d.mkdir(parents=True, exist_ok=True)
    path = unique_path(d, clean(os.path.basename(f.filename), 120)); f.save(path)
    try: load_img(path)
    except Exception as e: path.unlink(missing_ok=True); flash(f"Файл не открывается как изображение: {e}"); return back
    first = db().execute("SELECT COUNT(*) FROM agent_samples").fetchone()[0] == 0
    cur = db().execute("INSERT INTO agent_samples(name,filename,uploaded,status,active) VALUES(?,?,?,?,?)",
                       (request.form.get("name", "").strip() or path.stem, path.name, iso_now(), "studying", 1 if first else 0)); db().commit()
    bg_run(study_sample, cur.lastrowid); flash("Образец загружен. Агент его изучает, это занимает около минуты.")
    return back

def get_sample(sid): return db().execute("SELECT * FROM agent_samples WHERE id=?", (sid,)).fetchone() or abort(404)

@app.route("/agent/sample/<int:sid>/image")
@manager_only
def agent_sample_image(sid):
    p = sample_path(get_sample(sid))
    if not p.exists(): abort(404)
    return send_file(p)

@app.route("/agent/sample/<int:sid>/study", methods=["POST"])
@manager_only
def agent_sample_study(sid):
    get_sample(sid); db().execute("UPDATE agent_samples SET status='studying', error=NULL WHERE id=?", (sid,)); db().commit()
    bg_run(study_sample, sid); return redirect(url_for("agent_page"))

@app.route("/agent/sample/<int:sid>/activate", methods=["POST"])
@manager_only
def agent_sample_activate(sid):
    get_sample(sid); db().execute("UPDATE agent_samples SET active=0"); db().execute("UPDATE agent_samples SET active=1 WHERE id=?", (sid,)); db().commit()
    return redirect(url_for("agent_page"))

@app.route("/agent/sample/<int:sid>/notes", methods=["POST"])
@manager_only
def agent_sample_notes(sid):
    get_sample(sid); db().execute("UPDATE agent_samples SET notes=?, name=? WHERE id=?",
        (request.form.get("notes", "").strip(), request.form.get("name", "").strip() or get_sample(sid)["name"], sid)); db().commit()
    flash("Сохранено"); return redirect(url_for("agent_page"))

@app.route("/agent/sample/<int:sid>/delete", methods=["POST"])
@manager_only
def agent_sample_delete(sid):
    smp = get_sample(sid); sample_path(smp).unlink(missing_ok=True)
    db().execute("DELETE FROM agent_samples WHERE id=?", (sid,))
    if smp["active"]: db().execute("UPDATE agent_samples SET active=1 WHERE id=(SELECT MIN(id) FROM agent_samples)")
    db().commit(); flash("Образец удалён"); return redirect(url_for("agent_page"))


# ---------- файлы заказа: миниатюры, просмотр, открытие, массовые действия ----------
KIND_LABELS = {"material": "Материалы заказа", "result": "Выполненные работы", "portfolio": "Портфолио", "source": "Исходники для портфолио"}
try:
    import fitz                                           # PyMuPDF (необязательно): миниатюры первой страницы PDF
    HAS_FITZ = True
except ImportError:
    HAS_FITZ = False

EXT_GROUPS = {
    "img": (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg"),
    "design": (".psd", ".tif", ".tiff", ".ico", ".ai", ".eps", ".fig", ".sketch", ".indd", ".xd", ".cdr"),
    "pdf": (".pdf",), "doc": (".doc", ".docx", ".odt", ".rtf"), "sheet": (".xls", ".xlsx", ".ods", ".csv"),
    "slide": (".ppt", ".pptx", ".odp", ".key"), "archive": (".zip", ".rar", ".7z", ".tar", ".gz"),
    "vid": (".mp4", ".mov", ".avi", ".mkv", ".webm", ".wmv"), "aud": (".mp3", ".wav", ".m4a", ".ogg", ".flac"),
    "text": (".txt", ".md", ".log", ".json", ".xml", ".ini", ".yml", ".yaml", ".html", ".htm", ".css", ".js", ".py")}
TEXT_EXT = {".txt", ".md", ".log", ".json", ".xml", ".ini", ".yml", ".yaml", ".html", ".htm", ".css", ".js", ".py", ".csv"}
OFFICE_EXT = (".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp")
INLINE_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp",
               ".bmp": "image/bmp", ".svg": "image/svg+xml", ".pdf": "application/pdf", ".mp4": "video/mp4", ".webm": "video/webm",
               ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".ogg": "audio/ogg"}
# запускать на компьютере можно только безопасные типы (не программы и не скрипты)
OPEN_OK = set(sum((EXT_GROUPS[g] for g in ("img", "design", "pdf", "doc", "sheet", "slide", "archive", "vid", "aud")), ())) \
          | {".txt", ".md", ".log", ".json", ".xml", ".ini", ".yml", ".yaml", ".csv"}

def fmeta(name):
    ext = Path(name).suffix.lower()
    cls = next((g for g, exts in EXT_GROUPS.items() if ext in exts), "other")
    if ext == ".svg": kind = "svg"
    elif ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"): kind = "image"
    elif ext in (".psd", ".ai", ".tif", ".tiff", ".ico"): kind = "raster"
    elif ext == ".pdf": kind = "pdf"
    elif ext in (".mp4", ".webm"): kind = "video"
    elif ext in (".mp3", ".wav", ".m4a", ".ogg"): kind = "audio"
    elif ext in TEXT_EXT or ext in (".docx", ".zip"): kind = "text"
    else: kind = "other"
    thumb = kind in ("image", "svg", "raster") or ext in TEXT_EXT or ext in OFFICE_EXT or ext == ".zip" or (ext == ".pdf" and HAS_FITZ)
    return {"kind": kind, "cls": cls, "thumb": thumb, "label": (ext.lstrip(".").upper() or "FILE")[:4]}
app.jinja_env.globals["fmeta"] = fmeta

def fpath(o, f): return str(kind_dir(o, f["kind"]) / f["name"])
app.jinja_env.globals["fpath"] = fpath

def is_local(): return request.remote_addr in ("127.0.0.1", "::1")

def can_upload_kind(o, kind):
    if o["archived"]: return False
    if kind == "material" and not is_mgr(): return False
    if kind == "result" and o["status"] == "Выполнен" and not is_mgr(): return False
    return True

def can_delete_file(o, f):
    if o["archived"]: return False
    if is_mgr(): return True
    return f["kind"] != "material" and not (f["kind"] == "result" and o["status"] == "Выполнен")

def os_open(path, reveal=False):
    if os.name == "nt":
        if reveal: subprocess.Popen(["explorer", "/select,", str(path)])
        else: os.startfile(str(path))
    elif sys.platform == "darwin": subprocess.Popen(["open", "-R", str(path)] if reveal else ["open", str(path)])
    else: subprocess.Popen(["xdg-open", str(path.parent if reveal else path)])

def file_reply(o, kind, msg, ok=True):
    """Ответ для кнопок: JSON для запросов из окна просмотра, иначе сообщение и возврат в раздел заказа."""
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        from flask import jsonify
        return jsonify(ok=ok, msg=msg), (200 if ok else 400)
    if msg: flash(msg)
    return redirect(url_for("order", oid=o["id"]) + f"#sec-{kind}")

def file_text(p, limit=60000):
    """Текст файла для просмотра и миниатюр: txt и похожие, docx (абзацы), zip (список содержимого)."""
    import zipfile, html as _html
    ext = p.suffix.lower()
    if ext == ".docx":
        with zipfile.ZipFile(p) as zf: xml = zf.read("word/document.xml").decode("utf-8", "ignore")
        paras = [_html.unescape("".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", pr, re.S))) for pr in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S)]
        return "\n".join(x for x in paras if x.strip())[:limit]
    if ext == ".zip":
        with zipfile.ZipFile(p) as zf: return "\n".join(f"{i.filename}   ({human(i.file_size)})" for i in zf.infolist()[:300])
    raw = p.read_bytes()[:400000]
    for enc in ("utf-8-sig", "cp1251"):
        try: return raw.decode(enc)[:limit]
        except UnicodeDecodeError: pass
    return raw.decode("latin-1")[:limit]

def text_card(text, w=480, h=640):
    Image, _, ImageDraw, _ = pil()
    im = Image.new("RGB", (w, h), "white"); d = ImageDraw.Draw(im); d.rectangle((0, 0, w - 1, h - 1), outline=(210, 214, 212))
    font = get_font("sans", False, 22)
    for i, ln in enumerate(wrap_text(text.strip()[:2500] or "(пусто)", font, w - 48)[: (h - 40) // 30]):
        d.text((24, 20 + i * 30), ln, font=font, fill=(60, 66, 64))
    return im

def rgb_image(im):
    """Картинка в RGB на белом фоне: PSD бывает в CMYK, у AI бывает прозрачность."""
    Image, _, _, _ = pil()
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA"); bg = Image.new("RGB", im.size, "white"); bg.paste(im, mask=im.split()[-1]); return bg
    return im.convert("RGB")

def psd_image(p):
    """PSD: сохранённый композит (Pillow) → psd-tools (preview/composite/thumbnail)."""
    p = Path(p)
    try:
        im = load_img(p)
        if im.width >= 8 and im.height >= 8:
            return im
    except Exception:
        pass
    try:
        from psd_tools import PSDImage
    except Exception:
        raise ValueError("PSD не читается: нужен кодек psd-tools (pip install psd-tools)")
    if p.stat().st_size > 400 * 1024 * 1024:
        raise ValueError("PSD слишком большой для превью")
    try:
        psd = PSDImage.open(str(p))
        im = psd.topil()
        if im is None or im.width < 8 or im.height < 8:
            im = psd.composite()
        if im is None or im.width < 8 or im.height < 8:
            im = psd.thumbnail()
        if im is None or im.width < 8 or im.height < 8:
            raise ValueError("PSD не читается: нет сохранённого композита")
        return rgb_image(im)
    except ValueError:
        raise
    except Exception:
        raise ValueError("PSD не читается: файл повреждён или не поддерживается")

def epsi_preview(p):
    """Встроенный просмотр EPSI (%%BeginPreview) в начале AI: чёрно-белый или 8-битный растр."""
    p = Path(p)
    import re, io
    with p.open("rb") as fh:
        raw = fh.read(3_000_000)
    m = re.search(rb"%%BeginPreview:\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", raw)
    if not m:
        return None
    w, h, depth, lines = (int(x) for x in m.groups())
    if not (0 < w <= 4000 and 0 < h <= 4000) or depth not in (1, 8) or lines <= 0:
        return None
    end = raw.find(b"%%EndPreview", m.end())
    rows = [ln.strip() for ln in raw[m.end():end if end > 0 else len(raw)].splitlines()
            if ln.strip() and not ln.strip().startswith(b"%")]
    try:
        data = b"".join(bytes.fromhex(r.decode("ascii")) for r in rows)
    except ValueError:
        return None
    stride = (w + 7) // 8 if depth == 1 else w
    if len(data) < stride * h:
        return None
    Image, _, _, _ = pil()
    im = Image.frombytes("1" if depth == 1 else "L", (w, h), data[:stride * h], "raw",
                         "1" if depth == 1 else "L", stride, 1)
    return rgb_image(im)

def gs_image(p):
    """Рендер PostScript/AI кодеком Ghostscript во временный PNG. None, если Ghostscript не найден или не смог."""
    p = Path(p)
    import shutil, tempfile, time, subprocess
    exe = shutil.which("gswin64c") or shutil.which("gswin32c") or shutil.which("gs")
    if not exe:
        for name in ("gswin64c.exe", "gswin32c.exe", "gswin64c", "gswin32c"):
            cand = BASE / "tools" / name
            if cand.exists():
                exe = str(cand)
                break
    if not exe:
        return None
    out = Path(tempfile.gettempdir()) / f"orderspanel_gs_{os.getpid()}_{int(time.time() * 1000)}.png"
    try:
        proc = subprocess.run([exe, "-q", "-dNOPAUSE", "-dBATCH", "-dSAFER", "-dEPSCrop", "-sDEVICE=png16m",
                               "-r110", "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4",
                               f"-sOutputFile={out}", str(p)],
                              capture_output=True, timeout=120, creationflags=NOWIN)
        if proc.returncode == 0 and out.exists() and out.stat().st_size:
            im = load_img(out)
            if im.width >= 8 and im.height >= 8:
                return im
    except Exception:
        pass
    finally:
        out.unlink(missing_ok=True)
    return None

def ai_image(p):
    """AI: совместимость с PDF (PyMuPDF) → Ghostscript (если установлен) → встроенный просмотр EPSI."""
    p = Path(p)
    import io
    with p.open("rb") as fh:
        head = fh.read(1024)
    if b"%PDF" in head:
        if not HAS_FITZ:
            raise ValueError("для AI в формате PDF нужен PyMuPDF (pip install pymupdf)")
        import fitz
        with fitz.open(str(p)) as doc:
            pix = doc[0].get_pixmap(matrix=fitz.Matrix(1.6, 1.6), alpha=False)
            return load_img(io.BytesIO(pix.tobytes("png")))
    im = gs_image(p)
    if im is not None:
        return im
    im = epsi_preview(p)
    if im:
        return im
    raise ValueError("AI не читается: нет совместимости с PDF, не установлен Ghostscript и нет встроенного "
                     "просмотра — пересохраните файл в Illustrator с включённой совместимостью с PDF")

def thumb_image(p, ext):
    Image, _, _, _ = pil()
    if ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".ico"): return load_img(p)
    if ext == ".psd": return psd_image(p)
    if ext == ".ai": return ai_image(p)
    if ext == ".pdf":
        if not HAS_FITZ: raise ValueError("нужен PyMuPDF")
        with fitz.open(str(p)) as doc:
            pix = doc[0].get_pixmap(matrix=fitz.Matrix(1.6, 1.6)); return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if ext in OFFICE_EXT or ext == ".zip":
        import zipfile, io
        with zipfile.ZipFile(p) as zf:                    # у документов Office часто есть встроенная миниатюра
            for n in ("docProps/thumbnail.jpeg", "docProps/thumbnail.jpg", "docProps/thumbnail.png", "Thumbnails/thumbnail.png"):
                if n in zf.namelist(): return load_img(io.BytesIO(zf.read(n)))
    if ext in TEXT_EXT or ext in (".docx", ".zip"): return text_card(file_text(p, 2500))
    raise ValueError("для этого типа нет миниатюры")

def drop_thumbs(fid):
    for t in (STORAGE_ROOT / ".cache" / "thumbs").glob(f"{fid}_*.jpg"): t.unlink(missing_ok=True)

@app.route("/file/<int:fid>/thumb")
def file_thumb(fid):
    r, o, p = file_path(fid)
    if not p.exists(): abort(404)
    size, cache = (1600 if request.args.get("s") == "big" else 360), STORAGE_ROOT / ".cache" / "thumbs"
    cp = cache / f"{fid}_{size}_{int(p.stat().st_mtime)}.jpg"
    if not cp.exists():
        try:
            im = thumb_image(p, p.suffix.lower()); im.thumbnail((size, size)); cache.mkdir(parents=True, exist_ok=True)
            for old in cache.glob(f"{fid}_*.jpg"):
                if old != cp: old.unlink(missing_ok=True)
            im.save(cp, "JPEG", quality=82)
        except Exception: abort(404)
    resp = send_file(cp, mimetype="image/jpeg"); resp.headers["Cache-Control"] = "private, max-age=86400"; return resp

@app.route("/file/<int:fid>/view")
def file_view(fid):
    r, o, p = file_path(fid)
    if not p.exists(): abort(404)
    ext, mt = p.suffix.lower(), INLINE_MIME.get(p.suffix.lower())
    if not mt: return send_file(p, as_attachment=True, download_name=r["name"])   # html, js и прочее не показываем внутри программы
    resp = send_file(p, mimetype=mt, conditional=True)    # conditional: перемотка видео
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if ext == ".svg": resp.headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
    return resp

@app.route("/file/<int:fid>/text")
def file_text_view(fid):
    from flask import Response
    r, o, p = file_path(fid); ext = p.suffix.lower()
    if not p.exists() or (ext not in TEXT_EXT and ext not in (".docx", ".zip")): abort(404)
    try: txt = file_text(p)
    except Exception: abort(404)
    return Response(txt, mimetype="text/plain; charset=utf-8", headers={"X-Content-Type-Options": "nosniff"})

@app.route("/file/<int:fid>/open", methods=["POST"])
def file_open(fid):
    r, o, p = file_path(fid); reveal = request.args.get("mode") == "reveal"
    if not is_local(): return file_reply(o, r["kind"], "Открывать файлы на компьютере можно только с самого компьютера, где запущена программа", False)
    if not p.exists(): return file_reply(o, r["kind"], "Файл не найден в хранилище", False)
    if not reveal and p.suffix.lower() not in OPEN_OK:
        return file_reply(o, r["kind"], "Файлы этого типа из соображений безопасности не открываются из программы. Нажмите «Показать в папке» или скачайте файл.", False)
    try: os_open(p, reveal)
    except Exception as e: return file_reply(o, r["kind"], f"Не удалось открыть: {e}", False)
    return file_reply(o, r["kind"], None)

@app.route("/order/<int:oid>/folder/<kind>", methods=["POST"])
def section_folder(oid, kind):
    if kind not in KINDS: abort(404)
    o = get_order(oid)
    if not is_local(): return file_reply(o, kind, "Открывать папки можно только с самого компьютера, где запущена программа", False)
    d = kind_dir(o, kind)
    if not d.exists(): return file_reply(o, kind, "Папка раздела не найдена", False)
    try: os_open(d)
    except Exception as e: return file_reply(o, kind, f"Не удалось открыть папку: {e}", False)
    return file_reply(o, kind, None)

@app.route("/file/<int:fid>/rename", methods=["POST"])
def file_rename(fid):
    r, o, p = file_path(fid)
    if not can_delete_file(o, r): abort(403)
    new = clean(os.path.basename(request.form.get("name", "").strip()), 150)
    if not Path(new).suffix and Path(r["name"]).suffix: new += Path(r["name"]).suffix
    if not new or new == r["name"]: return file_reply(o, r["kind"], None)
    dst = p.with_name(new)
    if dst.exists(): return file_reply(o, r["kind"], "Файл с таким именем уже есть", False)
    try: p.rename(dst)
    except OSError as e: return file_reply(o, r["kind"], f"Не удалось переименовать: {e}", False)
    db().execute("UPDATE files SET name=? WHERE id=?", (new, fid)); db().commit(); touch(o["id"])
    return file_reply(o, r["kind"], f"Файл переименован: {new}")

def zip_response(o, rows, name):
    import zipfile, tempfile
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip"); tmp.close()
    stored = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".zip", ".rar", ".7z", ".mp4")
    with zipfile.ZipFile(tmp.name, "w") as zf:
        for r in rows:
            p = kind_dir(o, r["kind"]) / r["name"]
            if p.exists(): zf.write(p, f"{KINDS[r['kind']]}/{r['name']}", compress_type=zipfile.ZIP_STORED if p.suffix.lower() in stored else zipfile.ZIP_DEFLATED)
    resp = send_file(tmp.name, as_attachment=True, download_name=f"{clean(name, 60)}.zip", mimetype="application/zip")
    def cleanup():
        try: os.unlink(tmp.name)
        except OSError: pass
    resp.call_on_close(cleanup); return resp

@app.route("/order/<int:oid>/zip/<kind>")
def section_zip(oid, kind):
    if kind not in KINDS: abort(404)
    o = get_order(oid); rows = db().execute("SELECT * FROM files WHERE order_id=? AND kind=? ORDER BY id", (oid, kind)).fetchall()
    if not rows: flash("В разделе нет файлов"); return redirect(url_for("order", oid=oid) + f"#sec-{kind}")
    return zip_response(o, rows, f"{o['title']}_{KINDS[kind]}")

@app.route("/order/<int:oid>/files/bulk", methods=["POST"])
def files_bulk(oid):
    o = get_order(oid); action, target = request.form.get("action"), request.form.get("target", "")
    ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
    rows = db().execute(f"SELECT * FROM files WHERE order_id=? AND id IN ({','.join('?' * len(ids)) or 'NULL'})", [oid] + ids).fetchall() if ids else []
    back = redirect(url_for("order", oid=oid) + (f"#sec-{rows[0]['kind']}" if rows else ""))
    if not rows: flash("Ничего не выбрано"); return back
    if action == "zip": return zip_response(o, rows, f"{o['title']}_файлы")
    if action in ("pack", "pack_each", "unpack"):
        if not is_mgr(): abort(403)
        return files_pack_action(o, rows, action, back)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return back
    ok = err = 0
    if action in ("copy", "move"):
        if target not in KINDS or not can_upload_kind(o, target): flash("В этот раздел нельзя поместить файлы"); return back
        dest = kind_dir(o, target)
        for r in rows:
            src = kind_dir(o, r["kind"]) / r["name"]
            if r["kind"] == target: continue
            if not src.exists() or (action == "move" and not can_delete_file(o, r)): err += 1; continue
            dst = unique_path(dest, r["name"])
            if action == "copy":
                shutil.copy2(src, dst)
                db().execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)", (oid, target, dst.name, dst.stat().st_size, now()))
            else:
                shutil.move(str(src), str(dst)); db().execute("UPDATE files SET kind=?, name=? WHERE id=?", (target, dst.name, r["id"]))
            ok += 1
        db().commit(); touch(oid)
        flash(f"{'Скопировано' if action == 'copy' else 'Перемещено'} в «{KIND_LABELS[target]}»: {ok}" + (f". Не удалось: {err}" if err else ""))
    elif action == "delete":
        for r in rows:
            if not can_delete_file(o, r): err += 1; continue
            (kind_dir(o, r["kind"]) / r["name"]).unlink(missing_ok=True); drop_thumbs(r["id"])
            db().execute("DELETE FROM files WHERE id=?", (r["id"],)); ok += 1
        db().commit(); touch(oid)
        flash(f"Удалено файлов: {ok}" + (f". Нет прав на удаление: {err}" if err else ""))
    else: abort(400)
    return back


# ---------- синхронизация папок: файлы, добавленные или удалённые прямо в Windows ----------
SYNC_LOCK = threading.RLock()
LAST_SYNC = [0.0]
SYNC_FRESH = 3                                          # файлы моложе N секунд пропускаем: возможно, ещё копируются
SYNC_SKIP_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
SYNC_SKIP_SUFFIX = (".tmp", ".part", ".crdownload", ".download", ".partial", ".packing")

def sync_skip(name):
    n = name.lower()
    return n.startswith((".", "~$")) or n in SYNC_SKIP_NAMES or n.endswith(SYNC_SKIP_SUFFIX)

def sync_order(o):
    """Приводит список файлов заказа в соответствие с папками на диске. True, если что-то изменилось."""
    base = order_base(o)
    if not base.is_dir(): return False                   # папки нет (диск отключён, заказ переносится): ничего не удаляем
    c, changed, t_now = db(), False, time.time()
    with SYNC_LOCK:
        for kind, sub in KINDS.items():
            d = base / sub
            if not d.is_dir(): continue
            try: disk = {e.name: e.stat() for e in os.scandir(d) if e.is_file() and not sync_skip(e.name)}
            except OSError: continue
            seen = set()
            for r in c.execute("SELECT id, name, size FROM files WHERE order_id=? AND kind=? ORDER BY id", (o["id"], kind)).fetchall():
                if r["name"] in seen:                    # дубликат записи
                    c.execute("DELETE FROM files WHERE id=?", (r["id"],)); changed = True; continue
                seen.add(r["name"]); st = disk.get(r["name"])
                if st is None:                           # файл удалён в папке
                    c.execute("DELETE FROM files WHERE id=?", (r["id"],)); drop_thumbs(r["id"]); changed = True
                elif st.st_size != (r["size"] or 0):
                    c.execute("UPDATE files SET size=? WHERE id=?", (st.st_size, r["id"])); changed = True
            for name, st in disk.items():                # новые файлы, добавленные в папку вручную
                if name in seen or t_now - st.st_mtime < SYNC_FRESH: continue
                c.execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                          (o["id"], kind, name, st.st_size, datetime.fromtimestamp(st.st_mtime).strftime("%d.%m.%Y %H:%M")))
                changed = True
        if changed: c.commit()
    if changed and not o["archived"]: touch(o["id"])
    return changed

def sync_all(max_age=0):
    """Синхронизирует все заказы (и активные, и в архиве). max_age: не чаще, чем раз в N секунд."""
    if time.time() - LAST_SYNC[0] < max_age: return 0
    n = 0
    with SYNC_LOCK:
        LAST_SYNC[0] = time.time()
        for o in db().execute("SELECT * FROM orders").fetchall():
            try: n += 1 if sync_order(o) else 0
            except Exception as e: print(f"Синхронизация файлов заказа №{o['id']}: {e}")
    return n

def start_file_sync():
    try: every = int(cfg("SYNC_SECONDS", "10"))          # SYNC_SECONDS=0 в config.txt - выключить
    except ValueError: every = 10
    if every <= 0: return
    def loop():
        time.sleep(5)
        while True:
            try:
                with app.app_context(): sync_all()
            except Exception as e: print("Ошибка синхронизации файлов:", e)
            time.sleep(every)
    threading.Thread(target=loop, daemon=True).start()

def files_signature(oid):
    rows = db().execute("SELECT id, kind, name, size FROM files WHERE order_id=? ORDER BY id", (oid,)).fetchall()
    return hashlib.md5(json.dumps([tuple(r) for r in rows], ensure_ascii=False).encode("utf-8")).hexdigest()[:12]

@app.route("/order/<int:oid>/files/sig")
def files_sig(oid):
    from flask import jsonify
    o = get_order(oid); sync_order(o); return jsonify(sig=files_signature(oid))

@app.route("/files/sig")
def files_sig_all():
    """Общая подпись списка файлов (для автообновления списков заказов, портфолио и архива)."""
    from flask import jsonify
    sync_all(4)
    where, args = ("1=1", []) if is_mgr() else ("o.assignee_id=?", [g.user["id"]])
    rows = db().execute("SELECT f.order_id, f.kind, COUNT(*), COALESCE(SUM(f.size),0) FROM files f JOIN orders o ON o.id=f.order_id "
                        f"WHERE {where} GROUP BY f.order_id, f.kind ORDER BY f.order_id, f.kind", args).fetchall()
    return jsonify(sig=hashlib.md5(repr([tuple(r) for r in rows]).encode("utf-8")).hexdigest()[:12])


# ---------- сжатие файлов в ZIP (для заказов в архиве) ----------
PACK_STORED = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".zip", ".rar", ".7z", ".mp4", ".mov", ".mkv", ".avi", ".webm", ".mp3", ".m4a"}

def zip_group(o, kind, rows, stem):
    """Кладёт файлы rows одного раздела в один ZIP в той же папке, проверяет его и только потом удаляет исходники.
    -> (сколько файлов упаковано, имя архива, список ошибок)"""
    import zipfile, uuid
    d = kind_dir(o, kind)
    items = [(r, d / r["name"]) for r in rows if (d / r["name"]).is_file()]
    if not items: return 0, None, ["файлы не найдены в папке"]
    tmp = d / f".{uuid.uuid4().hex}.packing"             # временный файл: программа его не показывает
    try:
        with zipfile.ZipFile(tmp, "w", allowZip64=True) as zf:
            for r, p in items:
                zf.write(p, r["name"], compress_type=zipfile.ZIP_STORED if p.suffix.lower() in PACK_STORED else zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(tmp) as zf:
            if zf.testzip() is not None: raise RuntimeError("архив не прошёл проверку")
            sizes = {i.filename: i.file_size for i in zf.infolist()}
        for r, p in items:
            if sizes.get(r["name"]) != p.stat().st_size: raise RuntimeError(f"размер «{r['name']}» в архиве не совпал с оригиналом")
        with SYNC_LOCK:
            final = unique_path(d, clean(stem, 100) + ".zip"); os.replace(tmp, final)
            db().execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)", (o["id"], kind, final.name, final.stat().st_size, now()))
            errs, n = [], 0
            for r, p in items:                           # исходники удаляем только после успешной проверки
                try: p.unlink()
                except OSError as e: errs.append(f"{r['name']}: {e}"); continue
                db().execute("DELETE FROM files WHERE id=?", (r["id"],)); drop_thumbs(r["id"]); n += 1
            db().commit()
        return n, final.name, errs
    except Exception:
        tmp.unlink(missing_ok=True); raise

def unzip_row(o, r):
    """Распаковывает ZIP из программы в ту же папку и удаляет архив. Только плоские архивы (без папок и пароля)."""
    import zipfile
    d = kind_dir(o, r["kind"]); p = d / r["name"]
    if not p.is_file(): raise ValueError("файл не найден в папке")
    with zipfile.ZipFile(p) as zf:
        infos = zf.infolist()
        if not infos: raise ValueError("архив пуст")
        if any(i.is_dir() or "/" in i.filename or "\\" in i.filename or i.flag_bits & 1 for i in infos):
            raise ValueError("в архиве есть папки или он защищён паролем: распакуйте его вручную")
        if sum(i.file_size for i in infos) * 1.1 > shutil.disk_usage(d).free: raise ValueError("не хватает места на диске")
        made = []
        try:
            for i in infos:
                dst = unique_path(d, clean(i.filename, 150))
                with zf.open(i) as src, open(dst, "wb") as out: shutil.copyfileobj(src, out)
                made.append(dst)
                if dst.stat().st_size != i.file_size: raise RuntimeError(f"«{i.filename}» распакован не полностью")
        except Exception:
            for m in made: m.unlink(missing_ok=True)
            raise
    with SYNC_LOCK:
        for m in made:
            db().execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)", (o["id"], r["kind"], m.name, m.stat().st_size, now()))
        p.unlink(missing_ok=True); db().execute("DELETE FROM files WHERE id=?", (r["id"],)); drop_thumbs(r["id"]); db().commit()
    return len(made)

def pack_order(o, kinds=None):
    """Все файлы заказа: по одному ZIP на раздел. -> (файлов упаковано, архивов создано, ошибки)"""
    packed, zips, errs = 0, 0, []
    for kind in (kinds or KINDS):
        rows = [r for r in db().execute("SELECT * FROM files WHERE order_id=? AND kind=? ORDER BY id", (o["id"], kind)).fetchall()
                if not r["name"].lower().endswith(".zip")]
        if not rows: continue
        try:
            n, name, e = zip_group(o, kind, rows, f"Архив_{KIND_LABELS[kind]}_{date.today().isoformat()}")
            packed += n; zips += 1 if name else 0; errs += e
        except Exception as ex: errs.append(f"{KIND_LABELS[kind]}: {ex}")
    return packed, zips, errs

def pack_report(o, packed, zips, errs):
    msg = f"Сжато файлов: {packed}, создано архивов: {zips}. Исходные файлы удалены." if packed else "Нечего сжимать."
    if errs: msg += " Ошибки: " + "; ".join(errs[:4])
    return msg

def files_pack_action(o, rows, action, back):
    """pack - выбранные файлы в один ZIP; pack_each - каждый в свой ZIP; unpack - распаковать ZIP."""
    if action == "unpack":
        ok, errs = 0, []
        for r in rows:
            if not r["name"].lower().endswith(".zip"): continue
            try: ok += unzip_row(o, r)
            except Exception as e: errs.append(f"{r['name']}: {e}")
        flash((f"Распаковано файлов: {ok}" + (f". Ошибки: {'; '.join(errs)}" if errs else "")) if (ok or errs) else "Среди выбранных нет ZIP-файлов")
        return back
    if not o["archived"]: flash("Сжимать файлы в ZIP можно только у заказов в архиве"); return back
    rows = [r for r in rows if not r["name"].lower().endswith(".zip")]
    if not rows: flash("Нечего сжимать: выбранные файлы уже в ZIP"); return back
    packed, zips, errs = 0, 0, []
    try:
        if action == "pack_each":
            for r in rows:
                try:
                    n, name, e = zip_group(o, r["kind"], [r], Path(r["name"]).stem)
                    packed += n; zips += 1 if name else 0; errs += e
                except Exception as ex: errs.append(f"{r['name']}: {ex}")
        else:
            for kind in dict.fromkeys(r["kind"] for r in rows):
                n, name, e = zip_group(o, kind, [r for r in rows if r["kind"] == kind], f"Архив_{KIND_LABELS[kind]}_{date.today().isoformat()}")
                packed += n; zips += 1 if name else 0; errs += e
    except Exception as ex: errs.append(str(ex))
    flash(pack_report(o, packed, zips, errs)); return back

@app.route("/order/<int:oid>/pack/<kind>", methods=["POST"])
@manager_only
def section_pack(oid, kind):
    if kind not in KINDS: abort(404)
    o = get_order(oid)
    if not o["archived"]: flash("Сжимать файлы в ZIP можно только у заказов в архиве"); return redirect(url_for("order", oid=oid))
    flash(pack_report(o, *pack_order(o, [kind]))); return redirect(url_for("order", oid=oid) + f"#sec-{kind}")

@app.route("/order/<int:oid>/pack", methods=["POST"])
@manager_only
def order_pack(oid):
    o = get_order(oid)
    if not o["archived"]: flash("Сжимать файлы в ZIP можно только у заказов в архиве"); return back_to(url_for("order", oid=oid))
    flash(pack_report(o, *pack_order(o))); return back_to(url_for("order", oid=oid))


# ---------- настройки: папка хранилища ----------
def storage_source():
    if os.environ.get("STORAGE_ROOT"): return "переменная окружения STORAGE_ROOT"
    if load_settings().get("STORAGE_ROOT"): return "настройка в программе"
    if re.search(r"^\s*STORAGE_ROOT=", read_config_text(), re.M | re.I): return "config.txt"
    return "по умолчанию (рядом с программой)"

@app.route("/settings")
@manager_only
def settings_page():
    try: free = human(shutil.disk_usage(STORAGE_ROOT).free)
    except OSError: free = "?"
    return render("settings", net=network_info(), stor_src=storage_source(), free=free, note=STORAGE_NOTE, settings_file=SETTINGS, st=load_settings())

@app.route("/backups")
@manager_only
def backups_page():
    items = []
    for p in sorted(BACKUP_DIR.glob("*.zip"), reverse=True):
        items.append({"name": p.name, "size": human(p.stat().st_size), "mtime": datetime.fromtimestamp(p.stat().st_mtime).strftime("%d.%m.%Y %H:%M")})
    return render("backups", items=items, cloud=cfg("BACKUP_CLOUD_DIR", ""))

@app.route("/backups/make", methods=["POST"])
@manager_only
def backups_make():
    p = make_backup("manual")
    flash("Снимок создан: " + (p.name if p else "ошибка"))
    return redirect(url_for("backups_page"))

@app.route("/backups/restore", methods=["POST"])
@manager_only
def backups_restore():
    name = (request.form.get("name") or "").strip()
    p = BACKUP_DIR / name
    if not p.exists() or not name.endswith(".zip"):
        flash("Снимок не найден"); return redirect(url_for("backups_page"))
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        with zipfile.ZipFile(p) as zf: zf.extractall(td)
        td = Path(td)
        if (td / "orders.db").exists(): shutil.copy2(td / "orders.db", DB_PATH)
        if (td / "secret.key").exists(): shutil.copy2(td / "secret.key", KEY_PATH)
        if (td / "settings.json").exists(): shutil.copy2(td / "settings.json", SETTINGS)
    flash("Восстановлено. Перезапустите программу.")
    return redirect(url_for("backups_page"))

@app.route("/audit")
@manager_only
def audit_page():
    rows = db().execute("SELECT * FROM audit ORDER BY id DESC LIMIT 200").fetchall()
    return render("audit", rows=rows)

@app.route("/notifications")
def notifications_page():
    u = g.user
    if not u: return redirect(url_for("login"))
    sync_notifications(u)
    filt = request.args.get("filter", "all")
    kind = request.args.get("kind", "")
    where = ["user_id=?"]; args = [u["id"]]
    if filt == "unread": where.append("read=0")
    elif filt == "read": where.append("read=1")
    if kind: where.append("kind=?"); args.append(kind)
    rows = db().execute("SELECT * FROM notifications WHERE " + " AND ".join(where) + " ORDER BY id DESC LIMIT 200", args).fetchall()
    return render("notifications", rows=rows, filt=filt, kind=kind)

@app.route("/notification/<int:nid>/read", methods=["POST"])
def notification_read(nid):
    u = g.user
    if not u: return redirect(url_for("login"))
    db().execute("UPDATE notifications SET read=1, read_at=? WHERE id=? AND user_id=?", (iso_now(), nid, u["id"]))
    db().commit()
    return redirect(request.referrer or url_for("notifications_page"))

@app.route("/notifications/read_all", methods=["POST"])
def notifications_read_all():
    u = g.user
    if not u: return redirect(url_for("login"))
    db().execute("UPDATE notifications SET read=1, read_at=? WHERE user_id=? AND read=0", (iso_now(), u["id"]))
    db().commit()
    return redirect(request.referrer or url_for("notifications_page"))

@app.route("/templates")
@manager_only
def templates_page():
    rows = db().execute("SELECT t.*, c.name AS client_name FROM order_templates t LEFT JOIN clients c ON c.id=t.client_id ORDER BY t.id DESC").fetchall()
    return render("templates", rows=rows, clients=all_clients())

@app.route("/template/new", methods=["POST"])
@manager_only
def template_new():
    f = request.form
    name = (f.get("name") or "").strip()
    title = (f.get("title") or "").strip()
    if not name or not title: flash("Укажите имя и название шаблона"); return redirect(url_for("templates_page"))
    try: days = int(f.get("deadline_days", "0") or "0")
    except ValueError: days = 0
    cid = int(f["client_id"]) if (f.get("client_id") or "").isdigit() else None
    db().execute("INSERT INTO order_templates(name,title,description,client_id,deadline_days,created_by,created) VALUES(?,?,?,?,?,?,?)",
        (name, title, (f.get("description") or "").strip(), cid, days, g.user["id"], iso_now()))
    db().commit(); flash("Шаблон сохранён")
    return redirect(url_for("templates_page"))

@app.route("/template/<int:tid>/delete", methods=["POST"])
@manager_only
def template_delete(tid):
    db().execute("DELETE FROM order_templates WHERE id=?", (tid,)); db().commit(); flash("Шаблон удалён")
    return redirect(url_for("templates_page"))

@app.route("/template/<int:tid>/apply", methods=["POST"])
@manager_only
def template_apply(tid):
    t = db().execute("SELECT * FROM order_templates WHERE id=?", (tid,)).fetchone()
    if not t: flash("Шаблон не найден"); return redirect(url_for("templates_page"))
    deadline = (date.today() + timedelta(days=t["deadline_days"] or 0)).isoformat() if (t["deadline_days"] or 0) else ""
    cur = db().execute("INSERT INTO orders(title,description,client_id,deadline,status,folder,created,assignee_id) VALUES(?,?,?,?,?,?,?,?)",
        (t["title"], t["description"], t["client_id"], deadline, "Новый", "", iso_now(), None))
    db().commit(); flash("Заказ создан из шаблона")
    return redirect(url_for("order", oid=cur.lastrowid))

@app.route("/settings/storage", methods=["POST"])
@manager_only
def settings_storage():
    back = redirect(url_for("settings_page"))
    if os.environ.get("STORAGE_ROOT"):
        flash("Папка задана переменной окружения STORAGE_ROOT - из программы её не сменить"); return back
    raw = request.form.get("path", "").strip().strip('"')
    if not raw or not Path(raw).expanduser().is_absolute():
        flash("Укажите полный путь, например D:/Заказы"); return back
    new, mode = Path(raw).expanduser().resolve(), request.form.get("mode", "copy")
    if new == STORAGE_ROOT: flash("Это уже текущая папка"); return back
    if mode == "copy" and (STORAGE_ROOT in new.parents or new in STORAGE_ROOT.parents):
        flash("Новая папка не должна лежать внутри старой или содержать её"); return back
    try:
        new.mkdir(parents=True, exist_ok=True); t = new / ".write_test"; t.write_text("ok"); t.unlink()
    except OSError as e: flash(f"Нет доступа к папке: {e}"); return back
    if mode == "copy":
        if (new / "orders.db").exists():
            flash("В выбранной папке уже есть данные программы - выберите «Использовать как есть»"); return back
        try:                                              # база копируется штатно, остальное - файлы заказов и клиентов
            src, dst = sqlite3.connect(DB_PATH), sqlite3.connect(new / "orders.db")
            src.backup(dst); dst.close(); src.close()
            shutil.copytree(STORAGE_ROOT, new, ignore=shutil.ignore_patterns("orders.db*"), dirs_exist_ok=True)
        except (OSError, sqlite3.Error, shutil.Error) as e:
            flash(f"Не удалось скопировать данные: {e}"); return back
    try: st = load_settings(); st["STORAGE_ROOT"] = str(new); save_settings(st)
    except OSError as e: flash(f"Не удалось сохранить настройку: {e}"); return back
    threading.Timer(1.5, lambda: do_restart(plain=True)).start()
    return render("settings", done=True)

RUN_HOST, RUN_PORT = None, None                       # реальные адрес и порт запущенного сервера

def lan_addresses(port):
    """IPv4-адреса этого компьютера, по которым к нему можно подключиться из сети."""
    ips = set()
    try:
        for r in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET): ips.add(r[4][0])
    except OSError: pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk: sk.connect(("10.255.255.255", 1)); ips.add(sk.getsockname()[0])
    except OSError: pass
    out = []
    for ip in ips:
        if ip.startswith(("127.", "169.254.", "0.")): continue
        a, b = int(ip.split(".")[0]), int(ip.split(".")[1])
        vpn = a == 100 and 64 <= b <= 127
        priv = ip.startswith("192.168.") or a == 10 or (a == 172 and 16 <= b <= 31)
        out.append({"url": f"http://{ip}:{port}", "rank": 0 if priv else (2 if vpn else 1),
                    "note": "похоже на адрес VPN, для Wi-Fi не подойдёт" if vpn else ("" if priv else "нестандартная сеть")})
    return sorted(out, key=lambda x: (x["rank"], x["url"]))

def network_info():
    host, port = RUN_HOST or cfg("HOST", "127.0.0.1"), RUN_PORT or int(cfg("PORT", "5000"))
    lan = host in ("0.0.0.0", "::")
    return {"lan": lan, "port": port, "addrs": lan_addresses(port) if lan else [], "win": os.name == "nt",
            "env": bool(os.environ.get("HOST") or os.environ.get("PORT")),
            "local": request.remote_addr in ("127.0.0.1", "::1")}

def firewall_ps(port):
    """PowerShell-команда: запросить права администратора и открыть порт для частных сетей."""
    args = (f"/c netsh advfirewall firewall delete rule name=OrdersPanel >nul 2>&1 & netsh advfirewall firewall add rule "
            f"name=OrdersPanel dir=in action=allow protocol=TCP localport={port} profile=private,domain")
    return f"Start-Process cmd -Verb RunAs -WindowStyle Hidden -ArgumentList '{args}'"

@app.route("/settings/network", methods=["POST"])
@manager_only
def settings_network():
    back = redirect(url_for("settings_page"))
    if os.environ.get("HOST") or os.environ.get("PORT"):
        flash("Адрес или порт заданы переменной окружения - из программы их не сменить"); return back
    port = request.form.get("port", "").strip()
    if not port.isdigit() or not 1024 <= int(port) <= 65535:
        flash("Порт - число от 1024 до 65535"); return back
    st = load_settings(); st["HOST"] = "0.0.0.0" if request.form.get("lan") else "127.0.0.1"; st["PORT"] = port
    try: save_settings(st)
    except OSError as e: flash(f"Не удалось сохранить настройку: {e}"); return back
    threading.Timer(1.5, lambda: do_restart(plain=True)).start()
    return render("settings", done=True)

@app.route("/settings/firewall", methods=["POST"])
@manager_only
def settings_firewall():
    back = redirect(url_for("settings_page"))
    if os.name != "nt" or request.remote_addr not in ("127.0.0.1", "::1"):
        flash("Правило брандмауэра добавляется только на самом компьютере с программой под Windows"); return back
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-Command", firewall_ps(RUN_PORT or int(cfg("PORT", "5000")))], creationflags=NOWIN)
        flash("Подтвердите запрос Windows (запуск от имени администратора). После этого проверьте доступ с телефона.")
    except OSError as e: flash(f"Не удалось запустить настройку брандмауэра: {e}")
    return back

@app.route("/settings/notify", methods=["POST"])
@manager_only
def settings_notify():
    st = load_settings()
    with_pw = st.get("SMTP_PASS", "")
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_FROM", "SMTP_TO", "BACKUP_CLOUD_DIR", "HOURLY_RATE"):
        v = (request.form.get(k) or "").strip()
        if v: st[k] = v
        else: st.pop(k, None)
    pw = (request.form.get("SMTP_PASS") or "").strip()
    if pw: st["SMTP_PASS"] = pw
    if request.form.get("clear_smtp_pass"): st.pop("SMTP_PASS", None)
    try:
        save_settings(st); flash("Настройки уведомлений сохранены")
    except OSError as e:
        flash(f"Не удалось сохранить: {e}")
    return redirect(url_for("settings_page"))

@app.route("/settings/test-notify", methods=["POST"])
@manager_only
def settings_test_notify():
    try:
        notify_external("🔔 Тестовое уведомление из панели заказов")
        flash("Уведомление отправлено (проверьте Telegram/почту)")
    except Exception as e:
        flash(f"Ошибка отправки: {e}")
    return redirect(url_for("settings_page"))

class JsApi:                                              # диалог выбора папки для окна программы
    def pick_folder(self):
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
        r = webview.windows[0].create_file_dialog(kind)
        return r[0] if r else ""


# ---------- клиенты ----------
CLIENTS_DIR = "Клиенты"
PHOTO_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp"}

def now(): return datetime.now().strftime("%d.%m.%Y %H:%M")

def get_client(cid):
    return db().execute("SELECT * FROM clients WHERE id=?", (cid,)).fetchone() or abort(404)

def all_clients():
    return sorted(db().execute("SELECT * FROM clients").fetchall(), key=lambda r: r["name"].lower())

def create_client(name, phone="", email="", notes="", regular=0, telegram="", whatsapp=""):
    cur = db().execute("INSERT INTO clients(name,phone,email,notes,regular,telegram,whatsapp,created) VALUES(?,?,?,?,?,?,?,?)",
                       (name, phone, email, notes, regular, telegram, whatsapp, now()))
    db().commit(); return get_client(cur.lastrowid)

def client_dir(c):
    """Папка клиента: <хранилище>/Клиенты/<номер_имя>"""
    if not c["folder"]:
        leaf = f"{c['id']:04d}_{clean(c['name'], 40)}"
        db().execute("UPDATE clients SET folder=? WHERE id=?", (leaf, c["id"])); db().commit()
    else: leaf = c["folder"]
    return STORAGE_ROOT / CLIENTS_DIR / leaf

def save_photo(c, f):
    if not f or not f.filename: return False
    ext = Path(f.filename).suffix.lower()
    if ext not in PHOTO_EXT:
        flash("Фото: допустимы файлы PNG, JPG, GIF, WEBP"); return False
    d = client_dir(c); d.mkdir(parents=True, exist_ok=True)
    if c["photo"]: (d / c["photo"]).unlink(missing_ok=True)
    name = f"фото_{int(time.time())}{ext}"; f.save(d / name)
    db().execute("UPDATE clients SET photo=? WHERE id=?", (name, c["id"])); db().commit()
    return True

@app.route("/clients")
@manager_only
def clients():
    reg, q = request.args.get("regular") == "1", request.args.get("q", "").strip().lower()
    rows = db().execute("SELECT c.*, (SELECT COUNT(*) FROM orders o WHERE o.client_id=c.id) n FROM clients c "
                        + ("WHERE regular=1" if reg else "")).fetchall()
    rows = sorted([r for r in rows if not q or q in f"{r['name']} {r['phone'] or ''} {r['email'] or ''}".lower()],
                  key=lambda r: r["name"].lower())
    return render("clients", rows=rows, reg=reg, q=q)

@app.route("/clients/add", methods=["POST"])
@manager_only
def client_add():
    f = request.form; name = f.get("name", "").strip()
    if not name: flash("Укажите имя клиента"); return redirect(url_for("clients"))
    c = create_client(name, f.get("phone", "").strip(), f.get("email", "").strip(),
                      f.get("notes", "").strip(), 1 if f.get("regular") else 0,
                      f.get("telegram", "").strip(), f.get("whatsapp", "").strip())
    save_photo(c, request.files.get("photo")); flash(f"Клиент «{name}» добавлен")
    return redirect(url_for("client", cid=c["id"]))

@app.route("/client/<int:cid>")
@manager_only
def client(cid):
    c = get_client(cid)
    orders = db().execute("SELECT * FROM orders WHERE client_id=? ORDER BY id DESC", (cid,)).fetchall()
    portal_url = url_for("client_portal", token=ensure_portal_token(cid), _external=True) if request.args.get("portal") else None
    return render("client", c=c, orders=orders, portal_url=portal_url)

@app.route("/client/<int:cid>/edit", methods=["POST"])
@manager_only
def client_edit(cid):
    c = get_client(cid); f = request.form; name = f.get("name", "").strip() or c["name"]
    db().execute("UPDATE clients SET name=?,phone=?,email=?,notes=?,regular=?,telegram=?,whatsapp=? WHERE id=?",
        (name, f.get("phone", "").strip(), f.get("email", "").strip(), f.get("notes", "").strip(),
         1 if f.get("regular") else 0, f.get("telegram", "").strip(), f.get("whatsapp", "").strip(), cid))
    db().execute("UPDATE orders SET client=? WHERE client_id=?", (name, cid)); db().commit()
    if f.get("remove_photo") and c["photo"]:
        (client_dir(c) / c["photo"]).unlink(missing_ok=True)
        db().execute("UPDATE clients SET photo=NULL WHERE id=?", (cid,)); db().commit()
    save_photo(get_client(cid), request.files.get("photo"))
    flash("Сохранено"); return redirect(url_for("client", cid=cid))

def chat_url(kind, v):
    """Ссылка на чат: WhatsApp - по номеру, Telegram - по @нику, номеру или ссылке."""
    v = (v or "").strip()
    if not v: return None
    if kind == "wa":
        d = re.sub(r"\D", "", v); return f"https://wa.me/{d}" if d else None
    if IS_URL(v): return v
    if re.fullmatch(r"\+?[\d\s()\-]{6,}", v): return "https://t.me/+" + re.sub(r"\D", "", v)
    v = re.sub(r"^(?:t|telegram)\.me/", "", v)
    nick = re.sub(r"\W", "", v.lstrip("@")); return f"https://t.me/{nick}" if nick else None

@app.route("/client/<int:cid>/chat/<kind>")
@manager_only
def client_chat(cid, kind):
    c = get_client(cid)
    url = chat_url(kind, c["telegram"] if kind == "tg" else c["whatsapp"]) if kind in ("tg", "wa") else None
    if not url: abort(404)
    if request.remote_addr in ("127.0.0.1", "::1"):         # открываем в браузере по умолчанию, а не в окне программы
        webbrowser.open(url); return redirect(request.referrer or url_for("client", cid=cid))
    return redirect(url)

@app.route("/client/<int:cid>/photo")
def client_photo(cid):
    c = get_client(cid)
    if not c["photo"]: abort(404)
    if not is_mgr() and not db().execute("SELECT 1 FROM orders WHERE client_id=? AND assignee_id=?",
                                         (cid, g.user["id"])).fetchone(): abort(403)
    p = (client_dir(c) / c["photo"]).resolve()
    if STORAGE_ROOT not in p.parents or not p.exists(): abort(404)
    return send_file(p)

@app.route("/client/<int:cid>/delete", methods=["POST"])
@manager_only
def client_delete(cid):
    c = get_client(cid)
    if db().execute("SELECT 1 FROM orders WHERE client_id=?", (cid,)).fetchone():
        flash("У клиента есть заказы - удалить его нельзя"); return redirect(url_for("client", cid=cid))
    shutil.rmtree(client_dir(c), ignore_errors=True)
    db().execute("DELETE FROM clients WHERE id=?", (cid,)); db().commit()
    flash("Клиент удалён"); return redirect(url_for("clients"))


# ---------- заказы ----------
def executors():
    return db().execute("SELECT id, full_name FROM users WHERE role='executor' ORDER BY full_name").fetchall()

def all_users():
    return db().execute("SELECT id, full_name, role FROM users ORDER BY full_name").fetchall()

def tasks_for(oid):
    return db().execute("SELECT t.*, u.full_name AS assignee_name FROM tasks t LEFT JOIN users u ON u.id=t.assignee_id WHERE t.order_id=? ORDER BY CASE WHEN t.status='Выполнена' THEN 1 ELSE 0 END, t.priority DESC, COALESCE(t.due,'9999'), t.id", (oid,)).fetchall()

def get_task(tid):
    t = db().execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    if not t: abort(404)
    return t

def task_files(tid):
    return db().execute("SELECT f.* FROM task_files tf JOIN files f ON f.id=tf.file_id WHERE tf.task_id=? ORDER BY f.id DESC", (tid,)).fetchall()

@app.route("/")
def index():
    sync_all(4)
    status, q = request.args.get("status", ""), request.args.get("q", "").strip()
    ex, due = request.args.get("exec", ""), request.args.get("due", "")
    sort = request.args.get("sort", "new")
    group = request.args.get("group") == "1"
    client = request.args.get("client", "")
    hasf = request.args.get("has", "")
    where, args = ("1=1", []) if can_view_all() else ("assignee_id=?", [g.user["id"]])
    allo = db().execute(f"SELECT * FROM orders WHERE archived=0 AND {where} ORDER BY id DESC", args).fetchall()
    counts = {}
    for o in allo: counts[o["status"]] = counts.get(o["status"], 0) + 1
    cmap = {r["id"]: r for r in db().execute("SELECT * FROM clients")}
    nfiles = {r["order_id"]: (r["m"], r["r"], r["p"], r["s"]) for r in db().execute(
        "SELECT order_id, SUM(kind='material') m, SUM(kind='result') r, SUM(kind='portfolio') p, "
        "SUM(kind='source') s FROM files GROUP BY order_id")}
    def due_match(o):
        """Подходит ли заказ под выбранный фильтр срока."""
        if due == "none": return not o["deadline"]
        if due not in ("late", "soon", "week"): return True
        try: d = (date.fromisoformat(o["deadline"]) - date.today()).days
        except (TypeError, ValueError): return False
        if due == "late": return d < 0
        if due == "soon": return 0 <= d <= SOON_DAYS
        return d <= 7

    def match(o):
        if status and o["status"] != status: return False
        if ex == "none" and o["assignee_id"]: return False
        if ex not in ("", "none") and str(o["assignee_id"] or "") != ex: return False
        if not due_match(o): return False
        if q:
            c = cmap.get(o["client_id"])
            hay = " ".join(str(v or "") for v in (o["id"], o["title"], o["description"],
                                                  o["client"], c and c["name"], c and c["phone"])).lower()
            if q.lower() not in hay: return False
        if client and str(o["client_id"] or "") != client: return False
        if hasf:
            nf = nfiles.get(o["id"], (0, 0, 0, 0))
            m, r, p, s = nf
            tot = m + r + p + s
            if hasf == "none" and tot != 0: return False
            if hasf == "any" and tot == 0: return False
            if hasf == "material" and m == 0: return False
            if hasf == "result" and r == 0: return False
            if hasf == "portfolio" and p == 0: return False
            if hasf == "source" and s == 0: return False
        return True

    orders = [o for o in allo if match(o)]
    def _client_name(o):
        c = cmap.get(o["client_id"])
        return ((c["name"] if c else (o["client"] or "")) or "").lower()
    def _sort_key(o):
        if sort == "old": base = (o["id"],)
        elif sort == "deadline": base = (o["deadline"] or "9999-12-31", -o["id"])
        elif sort == "status": base = (STATUSES.index(o["status"]) if o["status"] in STATUSES else 99, -o["id"])
        else: base = (-o["id"],)
        return (_client_name(o), *base) if group else base
    orders.sort(key=_sort_key)
    # сколько заказов у каждого клиента в текущей выборке (для заголовков групп)
    client_counts = {}
    for o in orders:
        client_counts[_client_name(o)] = client_counts.get(_client_name(o), 0) + 1
    alerts = [(o, d) for o, d in ((o, due_info(o)) for o in allo) if d]
    alerts.sort(key=lambda a: a[1][0] != "late")
    tcounts = {r["order_id"]: (r["open"], r["total"]) for r in db().execute(
        "SELECT order_id, SUM(status<>'Выполнена' AND status<>'Отменена') open, COUNT(*) total FROM tasks GROUP BY order_id")}
    names = {u["id"]: u["full_name"] for u in db().execute("SELECT id, full_name FROM users")}
    return render("index", orders=orders, counts=counts, total=len(allo), alerts=alerts, nfiles=nfiles,
                  late_n=sum(1 for _, d in alerts if d[0] == "late"), names=names, statuses=STATUSES,
                  my_statuses=STATUSES if is_mgr() else (EXECUTOR_STATUSES if g.user["role"] == "executor" else []),
                  status=status, q=q, ex=ex, due=due, sort=sort, group=group, client=client, hasf=hasf, client_counts=client_counts, execs=executors() if is_mgr() else [],
                  regs={r["id"]: r["regular"] for r in db().execute("SELECT id, regular FROM clients")},
                  cmap=cmap, cls=all_clients() if is_mgr() else [],
                  tcounts=tcounts,
                  upd=safe_find() if is_mgr() else None, arch=archive_banner() if is_mgr() else None)

def init_order_folder(oid, title):
    """Создаёт папку заказа и подпапки разделов, возвращает имя папки."""
    folder = f"{oid:04d}_{clean(title, 40)}"
    db().execute("UPDATE orders SET folder=?, updated_at=? WHERE id=?", (folder, iso_now(), oid)); db().commit()
    o = get_order(oid)
    for k in KINDS: kind_dir(o, k)
    return folder

@app.route("/new", methods=["POST"])
@manager_only
def new():
    f = request.form; title = f.get("title", "").strip()
    if not title: flash("Укажите название заказа"); return redirect(url_for("index"))
    aid = int(f["assignee"]) if f.get("assignee", "").isdigit() else None
    cid = int(f["client_id"]) if f.get("client_id", "").isdigit() else None
    newname = f.get("new_client", "").strip()
    if cid is None and newname:
        cl = create_client(newname, f.get("new_phone", "").strip(), regular=1 if f.get("new_regular") else 0)
        save_photo(cl, request.files.get("new_photo")); cid = cl["id"]
    cname = get_client(cid)["name"] if cid else ""
    cur = db().execute(
        "INSERT INTO orders(title,client,client_id,description,deadline,created,assignee_id,source) VALUES(?,?,?,?,?,?,?,?)",
        (title, cname, cid, f.get("description", "").strip(), f.get("deadline", ""), now(), aid,
         (f.get("source") or "").strip() if f.get("source") in ORDER_SOURCES else ""))
    oid = cur.lastrowid
    try:
        folder = init_order_folder(oid, title)
    except OSError as e:
        flash(f"Не удалось создать папку заказа: {e}"); return redirect(url_for("order", oid=oid))
    o = get_order(oid)
    save_uploads(o, "material", request.files.getlist("files"))
    flash(f"Заказ №{oid} создан, папка: {folder}")
    return redirect(url_for("order", oid=oid))

@app.route("/order/<int:oid>")
def order(oid):
    o = get_order(oid)
    if not can_view_all() and o["assignee_id"] != g.user["id"]: abort(403)
    sync_order(o)
    files = db().execute("SELECT * FROM files WHERE order_id=? ORDER BY id DESC", (oid,)).fetchall()
    ex = db().execute("SELECT full_name FROM users WHERE id=?", (o["assignee_id"],)).fetchone()
    _tasks = tasks_for(oid)
    return render("order", o=o, statuses=STATUSES, execs=executors(), users=all_users(), cls=all_clients(), base=order_base(o), targets=[(k, KIND_LABELS[k]) for k in KINDS if can_upload_kind(o, k)],
                  target_kinds=[k for k in KINDS if can_upload_kind(o, k)], local=is_local(), arch_note=archive_note(o) if is_mgr() and not o["archived"] else "",
                  cl=get_client(o["client_id"]) if o["client_id"] else None, assignee=ex["full_name"] if ex else None,
                  materials=[x for x in files if x["kind"] == "material"],
                  sources=[x for x in files if x["kind"] == "source"], agent=agent_panel(o),
                  portfolio=[x for x in files if x["kind"] == "portfolio"],
                  results=[x for x in files if x["kind"] == "result"], can_delete_result=is_mgr() or o["status"] != "Выполнен",
                  tasks=_tasks, task_files_map={t["id"]: task_files(t["id"]) for t in _tasks}, fsig=files_signature(oid),
                  share_url=url_for("client_view", token=ensure_share_token(oid), _external=True),
                  paid=order_paid(oid), payments=db().execute("SELECT * FROM payments WHERE order_id=? ORDER BY id DESC", (oid,)).fetchall(),
                  seconds=order_seconds(oid), rate=hourly_rate(),
                  anns=db().execute("SELECT a.*, f.name fname FROM annotations a JOIN files f ON f.id=a.file_id WHERE a.order_id=? ORDER BY a.id", (oid,)).fetchall(),
                  qreplies=db().execute("SELECT * FROM quick_replies ORDER BY id DESC LIMIT 12").fetchall(),
                  msgs=db().execute("SELECT * FROM messages WHERE order_id=? ORDER BY id ASC", (oid,)).fetchall())

@app.route("/order/<int:oid>/edit", methods=["POST"])
@manager_only
def edit(oid):
    o = get_order(oid)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=oid))
    f = request.form
    aid = int(f["assignee"]) if f.get("assignee", "").isdigit() else None
    cid = int(f["client_id"]) if f.get("client_id", "").isdigit() else None
    cname = get_client(cid)["name"] if cid else ""
    db().execute("UPDATE orders SET title=?,client=?,client_id=?,description=?,deadline=?,status=?,assignee_id=?,source=? WHERE id=?",
        (f["title"].strip() or "Без названия", cname, cid, f.get("description", ""),
         f.get("deadline", ""), f.get("status", "Новый"), aid,
         (f.get("source") or "").strip() if f.get("source") in ORDER_SOURCES else "", oid))
    touch(oid); flash("Сохранено"); return redirect(url_for("order", oid=oid))

@app.route("/order/<int:oid>/status", methods=["POST"])
def set_status(oid):
    o = get_order(oid); s = request.form.get("status")
    nxt = request.form.get("next", "")
    dest = nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("order", oid=oid)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(dest)
    allowed = STATUSES if is_mgr() else EXECUTOR_STATUSES
    if s not in allowed or (o["status"] == "Выполнен" and not is_mgr()): abort(403)
    db().execute("UPDATE orders SET status=?,updated_at=? WHERE id=?", (s, iso_now(), oid)); db().commit()
    audit("status", "order", oid, o["status"], s)
    return redirect(dest)

@app.route("/order/<int:oid>/task/add", methods=["POST"])
def task_add(oid):
    o = get_order(oid)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=oid))
    f = request.form
    title = (f.get("title") or "").strip()
    if not title: flash("Введите название задачи"); return redirect(url_for("order", oid=oid) + "#sec-tasks")
    aid = int(f["assignee"]) if (f.get("assignee") or "").isdigit() else None
    if not is_mgr() and aid is None: aid = g.user["id"]
    due = (f.get("due") or "").strip()
    try: prio = int(f.get("priority", "0"))
    except ValueError: prio = 0
    desc = (f.get("description") or "").strip()
    db().execute("INSERT INTO tasks(order_id,title,description,assignee_id,due,status,priority,created,updated,created_by) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (oid, title, desc, aid, due, "Новая", prio, iso_now(), iso_now(), g.user["id"]))
    db().commit(); touch(oid); flash("Задача добавлена")
    return redirect(url_for("order", oid=oid) + "#sec-tasks")

@app.route("/task/<int:tid>/status", methods=["POST"])
def task_status(tid):
    t = get_task(tid); o = get_order(t["order_id"])
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=o["id"]) + "#sec-tasks")
    if not is_mgr() and t["created_by"] != g.user["id"] and t["assignee_id"] != g.user["id"]: abort(403)
    s = request.form.get("status", "")
    if s not in TASK_STATUSES: abort(400)
    db().execute("UPDATE tasks SET status=?,updated=? WHERE id=?", (s, iso_now(), tid)); db().commit(); touch(o["id"])
    nxt = request.form.get("next", "")
    dest = nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("order", oid=o["id"]) + "#sec-tasks"
    return redirect(dest)

@app.route("/task/<int:tid>/edit", methods=["POST"])
def task_edit(tid):
    t = get_task(tid); o = get_order(t["order_id"])
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=o["id"]) + "#sec-tasks")
    if not is_mgr() and t["created_by"] != g.user["id"] and t["assignee_id"] != g.user["id"]: abort(403)
    f = request.form
    title = (f.get("title") or "").strip() or t["title"]
    desc = (f.get("description") or "").strip()
    aid = int(f["assignee"]) if (f.get("assignee") or "").isdigit() else t["assignee_id"]
    due = (f.get("due") or "").strip()
    try: prio = int(f.get("priority", str(t["priority"])))
    except ValueError: prio = t["priority"]
    db().execute("UPDATE tasks SET title=?,description=?,assignee_id=?,due=?,priority=?,updated=? WHERE id=?",
        (title, desc, aid, due, prio, iso_now(), tid)); db().commit(); touch(o["id"]); flash("Задача сохранена")
    nxt = request.form.get("next", "")
    dest = nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("order", oid=o["id"]) + "#sec-tasks"
    return redirect(dest)

@app.route("/task/<int:tid>/delete", methods=["POST"])
def task_delete(tid):
    t = get_task(tid); o = get_order(t["order_id"])
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=o["id"]) + "#sec-tasks")
    if not is_mgr() and t["created_by"] != g.user["id"]: abort(403)
    db().execute("DELETE FROM task_files WHERE task_id=?", (tid,))
    db().execute("DELETE FROM tasks WHERE id=?", (tid,)); db().commit(); touch(o["id"]); flash("Задача удалена")
    nxt = request.form.get("next", "")
    dest = nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("order", oid=o["id"]) + "#sec-tasks"
    return redirect(dest)

@app.route("/task/<int:tid>/attach", methods=["POST"])
def task_attach(tid):
    t = get_task(tid); o = get_order(t["order_id"])
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=o["id"]) + "#sec-tasks")
    if not is_mgr() and t["created_by"] != g.user["id"] and t["assignee_id"] != g.user["id"]: abort(403)
    ids = request.form.getlist("file_ids")
    if not ids and request.form.get("file_id"): ids = [request.form.get("file_id")]
    n = 0
    for fid in ids:
        if not (fid or "").isdigit(): continue
        r = db().execute("SELECT * FROM files WHERE id=? AND order_id=?", (int(fid), o["id"])).fetchone()
        if not r or r["kind"] != "material": continue
        db().execute("INSERT OR IGNORE INTO task_files(task_id,file_id) VALUES(?,?)", (tid, int(fid))); n += 1
    db().commit(); touch(o["id"])
    if n: flash(f"Прикреплено файлов: {n}")
    nxt = request.form.get("next", "")
    dest = nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("order", oid=o["id"]) + "#sec-tasks"
    return redirect(dest)

@app.route("/task/<int:tid>/detach", methods=["POST"])
def task_detach(tid):
    t = get_task(tid); o = get_order(t["order_id"])
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=o["id"]) + "#sec-tasks")
    if not is_mgr() and t["created_by"] != g.user["id"] and t["assignee_id"] != g.user["id"]: abort(403)
    fid = request.form.get("file_id", "")
    if fid.isdigit():
        db().execute("DELETE FROM task_files WHERE task_id=? AND file_id=?", (tid, int(fid))); db().commit(); touch(o["id"])
    nxt = request.form.get("next", "")
    dest = nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("order", oid=o["id"]) + "#sec-tasks"
    return redirect(dest)

@app.route("/task/<int:tid>/timer/start", methods=["POST"])
def task_timer_start(tid):
    t = get_task(tid); o = get_order(t["order_id"])
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=o["id"]) + "#sec-tasks")
    if not is_mgr() and t["created_by"] != g.user["id"] and t["assignee_id"] != g.user["id"]: abort(403)
    if not t["timer_started"]:
        db().execute("UPDATE tasks SET timer_started=? WHERE id=?", (iso_now(), tid)); db().commit(); touch(o["id"])
    nxt = request.form.get("next", "")
    dest = nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("order", oid=o["id"]) + "#sec-tasks"
    return redirect(dest)

@app.route("/task/<int:tid>/timer/stop", methods=["POST"])
def task_timer_stop(tid):
    t = get_task(tid); o = get_order(t["order_id"])
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=o["id"]) + "#sec-tasks")
    if not is_mgr() and t["created_by"] != g.user["id"] and t["assignee_id"] != g.user["id"]: abort(403)
    if t["timer_started"]:
        try: started = datetime.strptime(t["timer_started"], "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError): started = None
        add = int((datetime.now() - started).total_seconds()) if started else 0
        if add < 0: add = 0
        db().execute("UPDATE tasks SET timer_seconds=COALESCE(timer_seconds,0)+?, timer_started=NULL WHERE id=?", (add, tid)); db().commit(); touch(o["id"])
    nxt = request.form.get("next", "")
    dest = nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("order", oid=o["id"]) + "#sec-tasks"
    return redirect(dest)

@app.route("/task/<int:tid>/timer/reset", methods=["POST"])
def task_timer_reset(tid):
    t = get_task(tid); o = get_order(t["order_id"])
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=o["id"]) + "#sec-tasks")
    if not is_mgr() and t["created_by"] != g.user["id"]: abort(403)
    db().execute("UPDATE tasks SET timer_seconds=0, timer_started=NULL WHERE id=?", (tid,)); db().commit(); touch(o["id"])
    nxt = request.form.get("next", "")
    dest = nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("order", oid=o["id"]) + "#sec-tasks"
    return redirect(dest)

@app.route("/tasks")
def tasks_page():
    status, due, q = request.args.get("status", ""), request.args.get("due", ""), request.args.get("q", "").strip()
    assignee = request.args.get("assignee", "")
    where, args = [], []
    if not is_mgr():
        where.append("(t.assignee_id=? OR t.created_by=?)"); args += [g.user["id"], g.user["id"]]
    elif assignee not in ("", "all"):
        if assignee == "none": where.append("t.assignee_id IS NULL")
        else: where.append("t.assignee_id=?"); args.append(int(assignee))
    if status: where.append("t.status=?"); args.append(status)
    sql = ("SELECT t.*, u.full_name AS assignee_name, o.title AS order_title FROM tasks t "
           "LEFT JOIN users u ON u.id=t.assignee_id JOIN orders o ON o.id=t.order_id")
    if where: sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY CASE WHEN t.status IN ('Выполнена','Отменена') THEN 1 ELSE 0 END, COALESCE(t.due,'9999'), t.priority DESC, t.id DESC"
    rows = db().execute(sql, args).fetchall()
    out = []
    for t in rows:
        if due in ("late", "soon", "week", "none"):
            if not t["due"]: 
                if due != "none": continue
            else:
                try: d = (date.fromisoformat(t["due"]) - date.today()).days
                except ValueError: d = 9999
                if due == "late" and not (d < 0 and t["status"] not in ("Выполнена", "Отменена")): continue
                if due == "soon" and not (0 <= d <= SOON_DAYS): continue
                if due == "week" and not (d <= 7): continue
                if due == "none": continue
        if q:
            hay = " ".join(str(v or "") for v in (t["title"], t["description"], t["order_title"])).lower()
            if q.lower() not in hay: continue
        out.append(t)
    open_n = sum(1 for t in out if t["status"] not in ("Выполнена", "Отменена"))
    return render("tasks", tasks=out, open_n=open_n, status=status, due=due, q=q, assignee=assignee,
                  users=all_users())

@app.route("/order/<int:oid>/upload/<kind>", methods=["POST"])
def upload(oid, kind):
    if kind not in KINDS: abort(404)
    if kind == "material" and not is_mgr(): abort(403)
    o = get_order(oid)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=oid))
    if kind == "result" and o["status"] == "Выполнен" and not is_mgr(): abort(403)
    n = save_uploads(o, kind, request.files.getlist("files"))
    if kind == "result" and n and o["status"] not in ("Выполнен", "На проверке"):
        db().execute("UPDATE orders SET status='На проверке' WHERE id=?", (oid,)); db().commit()
    if n and kind == "result":
        push(f"📎 Заказ №{oid} «{o['title']}»: загружены работы ({n}) — ждут проверки")
    flash(f"Загружено файлов: {n}" if n else "Файлы не выбраны")
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        from flask import jsonify
        return jsonify(ok=True, n=n)
    return redirect(url_for("order", oid=oid) + f"#sec-{kind}")

def file_path(fid):
    r = db().execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone() or abort(404)
    o = get_order(r["order_id"])
    p = (kind_dir(o, r["kind"]) / r["name"]).resolve()
    if order_base(o).resolve() not in p.parents: abort(403)
    return r, o, p

@app.route("/file/<int:fid>/versions")
def file_versions(fid):
    r, o, p = file_path(fid)
    vs = db().execute("SELECT * FROM file_versions WHERE file_id=? ORDER BY version DESC", (fid,)).fetchall()
    from flask import jsonify
    return jsonify([{"id": v["id"], "version": v["version"], "name": v["name"],
                    "size": v["size"], "uploaded": v["uploaded"]} for v in vs])


@app.route("/file/<int:fid>/restore/<int:vid>", methods=["POST"])
def restore_version(fid, vid):
    r, o, p = file_path(fid)
    v = db().execute("SELECT * FROM file_versions WHERE id=? AND file_id=?", (vid, fid)).fetchone()
    if not v: abort(404)
    vp = Path(v["path"])
    if not vp.exists(): abort(404)
    # сохранить текущую версию
    if p.exists():
        folder = p.parent; vdir = folder / ".versions"
        vdir.mkdir(parents=True, exist_ok=True)
        ver_no = db().execute("SELECT COALESCE(MAX(version),0)+1 FROM file_versions WHERE file_id=?", (fid,)).fetchone()[0]
        nvpath = vdir / f"{r['name']}.v{ver_no}"
        try: shutil.copy2(p, nvpath)
        except Exception: pass
        db().execute("INSERT INTO file_versions(file_id,version,name,size,uploaded,path) VALUES(?,?,?,?,?,?)",
            (fid, ver_no, r["name"], r["size"], r["uploaded"], str(nvpath)))
    # восстановить
    shutil.copy2(vp, p)
    db().execute("UPDATE files SET size=?, uploaded=? WHERE id=?", (p.stat().st_size, datetime.now().strftime("%d.%m.%Y %H:%M"), fid))
    db().commit(); touch(o["id"])
    flash(f"Восстановлена версия {v['version']}")
    return redirect(url_for("order", oid=r["order_id"]))


@app.route("/file/<int:fid>/approve", methods=["POST"])
@manager_only
def approve_file(fid):
    r, o, p = file_path(fid)
    db().execute("UPDATE files SET approval='approved' WHERE id=?", (fid,))
    db().commit(); touch(o["id"])
    flash(f"Файл «{r['name']}» утверждён")
    return redirect(url_for("order", oid=r["order_id"]))


@app.route("/file/<int:fid>/reject", methods=["POST"])
@manager_only
def reject_file(fid):
    r, o, p = file_path(fid)
    db().execute("UPDATE files SET approval='rejected' WHERE id=?", (fid,))
    db().commit(); touch(o["id"])
    flash(f"Файл «{r['name']}» отклонён")
    return redirect(url_for("order", oid=r["order_id"]))


@app.route("/s/<token>/file/<int:fid>/approve", methods=["POST"])
def client_approve_file(token, fid):
    o = client_order_or_404(token)
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=?", (fid, o["id"])).fetchone()
    if not r: abort(404)
    db().execute("UPDATE files SET approval='approved' WHERE id=?", (fid,))
    db().commit(); touch(o["id"])
    push(f"✅ Клиент одобрил файл «{r['name']}» (заказ №{o['id']})")
    return redirect(url_for("client_view", token=token))


@app.route("/s/<token>/file/<int:fid>/reject", methods=["POST"])
def client_reject_file(token, fid):
    o = client_order_or_404(token)
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=?", (fid, o["id"])).fetchone()
    if not r: abort(404)
    db().execute("UPDATE files SET approval='rejected' WHERE id=?", (fid,))
    db().commit(); touch(o["id"])
    push(f"❌ Клиент отклонил файл «{r['name']}» (заказ №{o['id']})")
    return redirect(url_for("client_view", token=token))


@app.route("/file/<int:fid>")
def download(fid):
    r, o, p = file_path(fid)
    if not p.exists(): abort(404)
    return send_file(p, as_attachment=True, download_name=r["name"])

@app.route("/file/<int:fid>/delete", methods=["POST"])
def delete_file(fid):
    r, o, p = file_path(fid)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=r["order_id"]))
    if not is_mgr() and (r["kind"] not in ("result", "portfolio", "source") or (r["kind"] == "result" and o["status"] == "Выполнен")): abort(403)
    if not trash_move(r, p):
        p.unlink(missing_ok=True)
    db().execute("DELETE FROM task_files WHERE file_id=?", (fid,))
    db().execute("DELETE FROM files WHERE id=?", (fid,)); db().commit(); touch(o["id"]); drop_thumbs(fid)
    audit("delete", "file", fid, r["name"], None)
    flash(f"Файл «{r['name']}» перемещён в корзину"); return redirect(url_for("order", oid=r["order_id"]))

@app.route("/order/<int:oid>/open", methods=["POST"])
@manager_only
def open_folder(oid):
    o = get_order(oid); d = order_base(o)
    if not o["archived"]: d.mkdir(parents=True, exist_ok=True)
    if not d.exists(): flash(f"Папка не найдена: {d}"); return redirect(url_for("order", oid=oid))
    if request.remote_addr not in ("127.0.0.1", "::1"):
        flash(f"Папка заказа: {d}")
    elif os.name == "nt": os.startfile(d)
    else:
        import subprocess; subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(d)])
    return redirect(url_for("order", oid=oid))

@app.route("/order/<int:oid>/delete", methods=["POST"])
@manager_only
def delete_order(oid):
    o = get_order(oid)
    shutil.rmtree(order_base(o), ignore_errors=True)
    for (fid_,) in db().execute("SELECT id FROM files WHERE order_id=?", (oid,)).fetchall(): drop_thumbs(fid_)
    db().execute("DELETE FROM task_files WHERE task_id IN (SELECT id FROM tasks WHERE order_id=?)", (oid,))
    db().execute("DELETE FROM tasks WHERE order_id=?", (oid,))
    db().execute("DELETE FROM files WHERE order_id=?", (oid,))
    db().execute("DELETE FROM orders WHERE id=?", (oid,)); db().commit()
    flash(f"Заказ №{oid} удалён вместе с папкой"); return redirect(url_for("index"))


# ---------- деньги, качество, портал, календарь и отчёты ----------
TRASH_DIR = STORAGE_ROOT / "Корзина"
try:
    TRASH_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    TRASH_DIR = STORAGE_ROOT / ".trash"
    TRASH_DIR.mkdir(parents=True, exist_ok=True)

def money(v):
    try: v = float(v or 0)
    except (TypeError, ValueError): v = 0
    return f"{v:,.2f}".replace(",", " ").replace(".", ",") + " ₽"
app.jinja_env.filters["money"] = money

def order_paid(oid):
    return db().execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE order_id=?", (oid,)).fetchone()[0] or 0

def order_seconds(oid):
    total = 0
    for t in db().execute("SELECT timer_seconds, timer_started FROM tasks WHERE order_id=?", (oid,)).fetchall():
        sec = t["timer_seconds"] or 0
        if t["timer_started"]:
            try: sec += max(0, (datetime.now() - datetime.strptime(t["timer_started"], "%Y-%m-%d %H:%M:%S")).total_seconds())
            except (TypeError, ValueError): pass
        total += sec
    return int(total)

def hourly_rate():
    try: return float(load_settings().get("HOURLY_RATE", cfg("HOURLY_RATE", "0")) or 0)
    except (TypeError, ValueError): return 0

@app.route("/order/<int:oid>/finance", methods=["POST"])
@manager_only
def order_finance(oid):
    o = get_order(oid)
    try: amount = float((request.form.get("amount") or "0").replace(",", "."))
    except ValueError: flash("Сумма должна быть числом"); return redirect(url_for("order", oid=oid))
    db().execute("UPDATE orders SET amount=? WHERE id=?", (amount, oid)); db().commit(); touch(oid)
    audit("amount", "order", oid, o["amount"], amount)
    flash("Стоимость заказа сохранена")
    return redirect(url_for("order", oid=oid))

@app.route("/order/<int:oid>/payment", methods=["POST"])
@manager_only
def order_payment(oid):
    o = get_order(oid)
    try: amount = float((request.form.get("amount") or "0").replace(",", "."))
    except ValueError: amount = 0
    if amount <= 0:
        flash("Сумма платежа должна быть больше нуля"); return redirect(url_for("order", oid=oid))
    note = (request.form.get("note") or "").strip()
    db().execute("INSERT INTO payments(order_id,amount,note,who,created) VALUES(?,?,?,?,?)",
                 (oid, amount, note, actor(), iso_now())); db().commit(); touch(oid)
    audit("payment", "order", oid, None, amount, note)
    push(f"💰 Заказ №{oid} «{o['title']}»: платёж {money(amount)}")
    flash(f"Платёж {money(amount)} добавлен")
    return redirect(url_for("order", oid=oid))

@app.route("/payment/<int:pid>/delete", methods=["POST"])
@manager_only
def payment_delete(pid):
    r = db().execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone() or abort(404)
    db().execute("DELETE FROM payments WHERE id=?", (pid,)); db().commit(); touch(r["order_id"])
    audit("payment_delete", "order", r["order_id"], r["amount"], None)
    return redirect(url_for("order", oid=r["order_id"]))

# --- техконтроль макетов ---
def preflight_check(p):
    """Проверка файла перед печатью: цвет, разрешение, размер, страницы."""
    info, issues, ext = {}, [], p.suffix.lower()
    try:
        if ext in (".psd", ".psb"):
            from psd_tools import PSDImage
            im = PSDImage.open(p)
            info["Размер"] = f"{im.width}×{im.height} px"
            mode = str(getattr(im, "color_mode", ""))
            info["Цвет"] = mode or "не определён"
            if "CMYK" not in mode.upper(): issues.append("Цветовой режим не CMYK — для печати нужен CMYK")
        elif ext in IMG_EXT or ext in (".tif", ".tiff"):
            from PIL import Image
            im = Image.open(p)
            info["Размер"] = f"{im.width}×{im.height} px"; info["Цвет"] = im.mode
            if im.mode not in ("CMYK", "L"): issues.append("Цветовой режим не CMYK — для печати нужен CMYK")
            dpi = im.info.get("dpi")
            if dpi and dpi[0]:
                info["Разрешение"] = f"{dpi[0]:.0f} dpi"
                if dpi[0] < 250: issues.append(f"Разрешение {dpi[0]:.0f} dpi ниже 300 — может быть зерно")
            else: issues.append("Не указано разрешение (DPI)")
        elif ext == ".pdf":
            import fitz
            doc = fitz.open(p)
            info["Страниц"] = str(doc.page_count)
            pg = doc[0]
            info["Размер"] = f"{pg.rect.width:.0f}×{pg.rect.height:.0f} pt"
            if doc.page_count > 1: issues.append(f"PDF из {doc.page_count} страниц — проверьте, что нужна одна")
        elif ext in (".ai", ".eps"):
            info["Формат"] = ext.upper().lstrip(".")
            info["Проверка"] = "векторный формат: проверьте шрифты в кривых и вылеты вручную"
        else:
            info["Проверка"] = "для этого типа автоматическая проверка не поддерживается"
    except Exception as e:
        issues.append(f"Не удалось прочитать файл: {e}")
    return {"info": info, "issues": issues, "ok": not issues}

@app.route("/preflight/<int:fid>", methods=["GET", "POST"])
def preflight_page(fid):
    r, o, p = file_path(fid)
    if request.method == "POST":
        res = preflight_check(p)
        db().execute("UPDATE files SET preflight=? WHERE id=?", (json.dumps(res, ensure_ascii=False), fid)); db().commit()
        audit("preflight", "file", fid, None, "ok" if res["ok"] else "; ".join(res["issues"]))
        flash("Проверка выполнена")
        return redirect(url_for("preflight_page", fid=fid))
    raw = r["preflight"]
    res = json.loads(raw) if raw else None
    result = res or {}
    rows = "".join(f"<tr><th>{_html.escape(str(k))}</th><td>{_html.escape(str(v))}</td></tr>" for k, v in result.get("info", {}).items())
    issues = "".join(f"<li>{_html.escape(i)}</li>" for i in result.get("issues", []))
    if res is None:
        verdict = "<p class='mute'>Файл ещё не проверялся.</p>"
    elif res["ok"]:
        verdict = "<div class='ok'>✔ Замечаний нет</div>"
    else:
        verdict = f"<div class='bad'>⚠ Замечания:</div><ul>{issues}</ul>"
    body = (f"<p><b>{_html.escape(r['name'])}</b> · заказ <a href='{url_for('order', oid=o['id'])}'>№{o['id']}</a></p>"
            f"{verdict}<table>{rows}</table>"
            f"<form method='post'><button>Проверить заново</button></form>")
    return simple_page("Техконтроль макета", body, ".ok{background:#d4edda;color:#155724;padding:8px 12px;border-radius:6px}.bad{background:#f8d7da;color:#721c24;padding:8px 12px;border-radius:6px;margin-bottom:8px}")

# --- доступ к клиентским ссылкам ---
def share_state(o):
    if o["share_revoked"]: return "revoked"
    exp = o["share_expires"]
    if exp:
        try:
            if datetime.strptime(exp, "%Y-%m-%d").date() < date.today(): return "expired"
        except ValueError: pass
    return "ok"

def share_key(token):
    return "share_ok_" + token

def share_authorized(token, o):
    return not o["share_pin_hash"] or bool(session.get(share_key(token)))

def client_order_or_404(token):
    """Заказ по клиентской ссылке: только действующая ссылка и верный код."""
    o = get_order_by_token(token)
    if not o or share_state(o) != "ok" or not share_authorized(token, o): abort(404)
    return o

def log_share(o, action):
    try:
        db().execute("INSERT INTO share_access(order_id,token,at,ip,action) VALUES(?,?,?,?,?)",
                     (o["id"], o["share_token"], iso_now(), request.remote_addr, action)); db().commit()
    except Exception:
        pass

@app.route("/s/<token>/pin", methods=["POST"])
def client_pin(token):
    o = get_order_by_token(token)
    if not o: abort(404)
    if o["share_pin_hash"] and check_password_hash(o["share_pin_hash"], request.form.get("pin", "")):
        session[share_key(token)] = True
    else:
        flash("Неверный код доступа")
    return redirect(url_for("client_view", token=token))

@app.route("/order/<int:oid>/share/settings", methods=["POST"])
@manager_only
def share_settings(oid):
    o = get_order(oid)
    days = (request.form.get("days") or "0").strip()
    pin = (request.form.get("pin") or "").strip()
    try: days_n = max(0, min(3650, int(days or 0)))
    except ValueError: days_n = 0
    exp = (date.today() + timedelta(days=days_n)).isoformat() if days_n else None
    revoked = 1 if request.form.get("revoke") else 0
    pin_hash = o["share_pin_hash"]
    if pin: pin_hash = generate_password_hash(pin)
    elif request.form.get("clear_pin"): pin_hash = None
    db().execute("UPDATE orders SET share_expires=?, share_pin_hash=?, share_revoked=? WHERE id=?",
                 (exp, pin_hash, revoked, oid)); db().commit()
    audit("share_settings", "order", oid, None, f"days={days_n} pin={'да' if pin_hash else 'нет'} revoke={revoked}")
    flash("Настройки ссылки сохранены")
    return redirect(url_for("order", oid=oid) + "#share")

@app.route("/order/<int:oid>/share/log")
@manager_only
def share_log(oid):
    o = get_order(oid)
    rows = db().execute("SELECT * FROM share_access WHERE order_id=? ORDER BY id DESC LIMIT 100", (oid,)).fetchall()
    body = "<table><tr><th>Когда</th><th>IP</th><th>Действие</th></tr>" + "".join(
        f"<tr><td>{_html.escape(r['at'] or '')}</td><td>{_html.escape(r['ip'] or '')}</td><td>{_html.escape(r['action'] or '')}</td></tr>" for r in rows) + "</table>"
    if not rows: body = "<p class='mute'>Открытий пока не было.</p>"
    return simple_page(f"Журнал доступа к заказу №{oid}", body)

# --- замечания клиента на макете ---
@app.route("/s/<token>/f/<int:fid>/raw")
def client_file_raw(token, fid):
    o = client_order_or_404(token)
    _, p = client_file_path(o, fid)
    return send_file(p)

@app.route("/s/<token>/annotate/<int:fid>", methods=["POST"])
def client_annotate(token, fid):
    o = client_order_or_404(token)
    f = db().execute("SELECT * FROM files WHERE id=? AND order_id=?", (fid, o["id"])).fetchone() or abort(404)
    text = (request.form.get("text") or "").strip()
    if not text: flash("Напишите замечание"); return redirect(url_for("client_view", token=token) + "#files")
    try: x = max(0.0, min(100.0, float(request.form.get("x") or 50))); y = max(0.0, min(100.0, float(request.form.get("y") or 50)))
    except ValueError: x = y = 50.0
    db().execute("INSERT INTO annotations(file_id,order_id,x,y,text,author_type,author_name,created) VALUES(?,?,?,?,?,?,?,?)",
                 (fid, o["id"], x, y, text, "client", o["client"] or "Клиент", iso_now())); db().commit()
    touch(o["id"])
    push(f"💬 Заказ №{o['id']}: замечание клиента на макете «{f['name']}» — {text}")
    flash("Замечание добавлено")
    return redirect(url_for("client_view", token=token) + "#files")

@app.route("/order/<int:oid>/annotation/<int:aid>/delete", methods=["POST"])
@manager_only
def annotation_delete(oid, aid):
    db().execute("DELETE FROM annotations WHERE id=? AND order_id=?", (aid, oid)); db().commit()
    return redirect(url_for("order", oid=oid) + "#notes")

# --- уведомления вне панели ---
def notify_external(text):
    token, chat = cfg("TELEGRAM_BOT_TOKEN", ""), cfg("TELEGRAM_CHAT_ID", "")
    if token and chat:
        try:
            from urllib.request import urlopen, Request
            from urllib.parse import urlencode
            data = urlencode({"chat_id": chat, "text": text}).encode()
            urlopen(Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data), timeout=15).read()
        except Exception:
            pass
    host, user = cfg("SMTP_HOST", ""), cfg("SMTP_USER", "")
    if host:
        try:
            import smtplib
            from email.mime.text import MIMEText
            from email.header import Header
            msg = MIMEText(text, "plain", "utf-8")
            msg["Subject"] = Header("Панель заказов", "utf-8")
            msg["From"] = cfg("SMTP_FROM", "") or user
            msg["To"] = cfg("SMTP_TO", "")
            port = int(cfg("SMTP_PORT", "465"))
            srv = smtplib.SMTP_SSL(host, port, timeout=20) if port == 465 else smtplib.SMTP(host, port, timeout=20)
            if user: srv.login(user, cfg("SMTP_PASS", ""))
            srv.send_message(msg); srv.quit()
        except Exception:
            pass

def push(text):
    """Внешнее уведомление в фоне, чтобы не тормозить запрос."""
    if cfg("TELEGRAM_BOT_TOKEN", "") or cfg("SMTP_HOST", ""):
        threading.Thread(target=notify_external, args=(text,), daemon=True).start()

def reminder_loop():
    """Раз в час: напоминания о просроченных заказах и задачах (не чаще раза в день)."""
    time.sleep(60)
    while True:
        try:
            with app.app_context():
                key = "reminded:" + date.today().isoformat()
                if kv_get(key, "") != "1":
                    lines = []
                    for o in db().execute("SELECT * FROM orders WHERE archived=0 AND status<>'Выполнен'").fetchall():
                        if o["deadline"]:
                            try:
                                delta = (date.fromisoformat(o["deadline"]) - date.today()).days
                                if delta < 0:
                                    lines.append(f"• заказ №{o['id']} «{o['title']}» — просрочен, срок {o['deadline']}")
                                elif delta <= 3:
                                    lines.append(f"• заказ №{o['id']} «{o['title']}» — срок через {delta} дн. ({o['deadline']})")
                            except ValueError: pass
                        if o["updated_at"]:
                            try:
                                idle = (datetime.now() - datetime.strptime(o["updated_at"], "%Y-%m-%d %H:%M:%S")).days
                                if idle >= 5:
                                    lines.append(f"• заказ №{o['id']} «{o['title']}» без движения {idle} дн.")
                            except (TypeError, ValueError): pass
                    for t in db().execute("SELECT t.*, o.title otitle FROM tasks t JOIN orders o ON o.id=t.order_id WHERE t.status NOT IN ('Выполнена','Отменена') AND t.due IS NOT NULL AND t.due<>''").fetchall():
                        try:
                            if date.fromisoformat(t["due"]) < date.today():
                                lines.append(f"• задача «{t['title']}» (заказ №{t['order_id']}) — срок {t['due']}")
                        except ValueError: pass
                    if lines:
                        push("⏰ Просрочены:\n" + "\n".join(lines[:20]))
                    kv_set(key, "1")
        except Exception:
            pass
        time.sleep(3600)

# --- корзина ---
def trash_move(r, p):
    try: TRASH_DIR.mkdir(parents=True, exist_ok=True)
    except OSError: return False
    dest = TRASH_DIR / f"{r['id']}_{clean(r['name'], 120)}"
    try: shutil.move(str(p), str(dest))
    except OSError: return False
    db().execute("INSERT INTO trash(order_id,kind,name,size,path,deleted,who) VALUES(?,?,?,?,?,?,?)",
                 (r["order_id"], r["kind"], r["name"], r["size"], str(dest), iso_now(), actor()))
    return True

@app.route("/trash")
@manager_only
def trash_page():
    rows = db().execute("SELECT t.*, o.title otitle FROM trash t LEFT JOIN orders o ON o.id=t.order_id ORDER BY t.id DESC LIMIT 300").fetchall()
    body = "<table><tr><th>Когда</th><th>Заказ</th><th>Файл</th><th>Размер</th><th>Кто</th><th></th></tr>"
    for r in rows:
        body += (f"<tr><td>{_html.escape(r['deleted'] or '')}</td><td>№{r['order_id']} {_html.escape(r['otitle'] or '')}</td>"
                 f"<td>{_html.escape(r['name'])}</td><td>{human(r['size'] or 0)}</td><td>{_html.escape(r['who'] or '')}</td>"
                 f"<td><form method='post' action='{url_for('trash_restore', tid=r['id'])}'><button>Восстановить</button></form></td></tr>")
    body += "</table>" if rows else "<p class='mute'>Корзина пуста.</p>"
    return simple_page("Корзина", body)

@app.route("/trash/<int:tid>/restore", methods=["POST"])
@manager_only
def trash_restore(tid):
    r = db().execute("SELECT * FROM trash WHERE id=?", (tid,)).fetchone() or abort(404)
    o = db().execute("SELECT * FROM orders WHERE id=?", (r["order_id"],)).fetchone()
    if not o: flash("Заказ уже удалён"); return redirect(url_for("trash_page"))
    folder = kind_dir(o, r["kind"])
    dest = unique_path(folder, r["name"])
    if not Path(r["path"]).exists():
        flash("Файл в корзине не найден"); return redirect(url_for("trash_page"))
    shutil.move(r["path"], dest)
    db().execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                 (o["id"], r["kind"], dest.name, dest.stat().st_size, now()))
    db().execute("DELETE FROM trash WHERE id=?", (tid,)); db().commit(); touch(o["id"])
    flash("Файл восстановлен")
    return redirect(url_for("trash_page"))

# --- каталог услуг и коммерческое предложение ---
@app.route("/services", methods=["GET", "POST"])
@manager_only
def services_page():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        try: price = float((request.form.get("price") or "0").replace(",", "."))
        except ValueError: price = 0
        if name:
            db().execute("INSERT INTO services(name,price,unit) VALUES(?,?,?)", (name, price, request.form.get("unit", "шт"))); db().commit()
            flash("Услуга добавлена")
        return redirect(url_for("services_page"))
    rows = db().execute("SELECT * FROM services ORDER BY id").fetchall()
    body = ("<form method='post' class='row'><input name='name' placeholder='Название услуги' required>"
            "<input name='price' placeholder='Цена' style='max-width:120px'><input name='unit' value='шт' style='max-width:80px'><button>Добавить</button></form>"
            "<table><tr><th>Услуга</th><th>Цена</th><th>Ед.</th><th></th></tr>")
    for r in rows:
        body += (f"<tr><td>{_html.escape(r['name'])}</td><td>{money(r['price'])}</td><td>{_html.escape(r['unit'] or '')}</td>"
                 f"<td><form method='post' action='{url_for('service_delete', sid=r['id'])}'><button>✕</button></form></td></tr>")
    body += "</table>"
    return simple_page("Услуги и цены", body, ".row{display:flex;gap:8px;margin:12px 0}input,button{padding:8px}")

@app.route("/service/<int:sid>/delete", methods=["POST"])
@manager_only
def service_delete(sid):
    db().execute("DELETE FROM services WHERE id=?", (sid,)); db().commit()
    return redirect(url_for("services_page"))

@app.route("/order/<int:oid>/quote")
@manager_only
def quote_page(oid):
    o = get_order(oid)
    cl = get_client(o["client_id"]) if o["client_id"] else None
    items = db().execute("SELECT * FROM quote_items WHERE order_id=? ORDER BY id", (oid,)).fetchall()
    services = db().execute("SELECT * FROM services WHERE active=1 ORDER BY id").fetchall()
    total = sum(float(i["qty"] or 0) * float(i["price"] or 0) for i in items)
    body = (f"<p><b>Клиент:</b> {_html.escape(cl['name'] if cl else (o['client'] or '—'))} · <b>Заказ №{o['id']}</b></p>"
            f"<p class='mute'>Срок: {_html.escape(o['deadline'] or '—')} · Статус: {_html.escape(o['status'])}</p>"
            f"<h2>Коммерческое предложение</h2><table><tr><th>Позиция</th><th>Кол-во</th><th>Цена</th><th>Сумма</th><th></th></tr>")
    for i in items:
        s = float(i["qty"] or 0) * float(i["price"] or 0)
        body += (f"<tr><td>{_html.escape(i['name'])}</td><td>{float(i['qty'] or 0):g}</td><td>{money(i['price'])}</td><td>{money(s)}</td>"
                 f"<td><form method='post' action='{url_for('quote_item_delete', iid=i['id'])}'><button>✕</button></form></td></tr>")
    body += f"<tr><th colspan='3'>Итого</th><th colspan='2'>{money(total)}</th></tr></table>"
    body += (f"<form method='post' action='{url_for('quote_item_add', oid=oid)}' class='row'>"
             f"<select name='service_id'>" + "".join(f"<option value='{s['id']}'>{_html.escape(s['name'])} — {money(s['price'])}</option>" for s in services) + "</select>"
             "<input name='qty' value='1' style='max-width:90px'><button>Добавить позицию</button></form>")
    body += (f"<div class='actions'><button onclick='window.print()'>🖨 Печать / PDF</button>"
             f"<form method='post' action='{url_for('order_finance', oid=oid)}' style='display:inline'><input type='hidden' name='amount' value='{total:.2f}'><button>Записать сумму в заказ</button></form></div>")
    return simple_page(f"КП по заказу №{oid}", body, ".row{display:flex;gap:8px;margin:12px 0}input,select,button{padding:8px}.actions{margin-top:16px;display:flex;gap:8px}@media print{body{background:#fff}a,form,.actions{display:none!important}}")

@app.route("/order/<int:oid>/quote/add", methods=["POST"])
@manager_only
def quote_item_add(oid):
    get_order(oid)
    sid = request.form.get("service_id", "")
    s = db().execute("SELECT * FROM services WHERE id=?", (int(sid),)).fetchone() if sid.isdigit() else None
    if not s: flash("Выберите услугу"); return redirect(url_for("quote_page", oid=oid))
    try: qty = max(0.01, float((request.form.get("qty") or "1").replace(",", ".")))
    except ValueError: qty = 1
    db().execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)", (oid, s["name"], qty, s["price"]))
    db().commit()
    return redirect(url_for("quote_page", oid=oid))

@app.route("/quote/item/<int:iid>/delete", methods=["POST"])
@manager_only
def quote_item_delete(iid):
    r = db().execute("SELECT order_id FROM quote_items WHERE id=?", (iid,)).fetchone() or abort(404)
    db().execute("DELETE FROM quote_items WHERE id=?", (iid,)); db().commit()
    return redirect(url_for("quote_page", oid=r["order_id"]))

# --- публичная заявка (бриф) ---
@app.route("/brief", methods=["GET", "POST"])
def brief_page():
    if request.method == "POST":
        f = request.form
        name = (f.get("name") or "").strip()
        title = (f.get("title") or "").strip()
        contact = (f.get("contact") or "").strip()
        desc = (f.get("description") or "").strip()
        if not name or not title or not contact:
            flash("Заполните имя, контакт и задачу")
            return redirect(url_for("brief_page"))
        cid = None
        c = db().execute("SELECT id FROM clients WHERE name=?", (name,)).fetchone()
        if c: cid = c["id"]
        else:
            cur = db().execute("INSERT INTO clients(name,phone,notes,regular,created) VALUES(?,?,?,0,?)", (name, contact, "Заявка с сайта", now()))
            cid = cur.lastrowid
        deadline = (f.get("deadline") or "").strip()
        full = desc + (f"\n\nКонтакт: {contact}" if contact else "")
        cur = db().execute("INSERT INTO orders(title,client,client_id,description,deadline,status,folder,created) VALUES(?,?,?,?,?,?,?,?)",
                           (title, name, cid, full, deadline, "Новый", "", iso_now()))
        oid = cur.lastrowid
        try: init_order_folder(oid, title)
        except OSError: pass
        push(f"📥 Новая заявка: {name} — «{title}» ({contact})")
        return simple_page("Заявка отправлена", f"<p>Спасибо! Заявка №{oid} принята, мы свяжемся с вами.</p><p><a href='{url_for('brief_page')}'>Отправить ещё одну</a></p>")
    body = ("<form method='post'><label>Ваше имя / компания</label><input name='name' required>"
            "<label>Контакт (телефон, Telegram, e-mail)</label><input name='contact' required>"
            "<label>Что нужно сделать</label><input name='title' required>"
            "<label>Желаемый срок</label><input type='date' name='deadline'>"
            "<label>Подробности</label><textarea name='description' rows='6'></textarea><button>Отправить заявку</button></form>")
    return simple_page("Оставить заявку", body, "form{max-width:560px}label{display:block;margin:12px 0 4px;color:#64748b;font-size:14px}input,textarea,button{width:100%;padding:9px;box-sizing:border-box}button{margin-top:14px;background:#0f766e;color:#fff;border:0;border-radius:6px;cursor:pointer}")

# --- портал клиента ---
def ensure_portal_token(cid):
    c = get_client(cid)
    tok = c["portal_token"]
    if not tok:
        tok = secrets.token_urlsafe(16)
        db().execute("UPDATE clients SET portal_token=? WHERE id=?", (tok, cid)); db().commit()
    return tok

@app.route("/client/<int:cid>/portal", methods=["POST"])
@manager_only
def client_portal_create(cid):
    ensure_portal_token(cid)
    return redirect(url_for("client", cid=cid, portal=1))

@app.route("/c/<token>")
def client_portal(token):
    c = db().execute("SELECT * FROM clients WHERE portal_token=?", (token,)).fetchone()
    if not c: abort(404)
    rows = db().execute("SELECT * FROM orders WHERE client_id=? AND archived=0 ORDER BY id DESC", (c["id"],)).fetchall()
    if not rows:
        return simple_page("Личный кабинет", f"<p class='mute'>{_html.escape(c['name'])}: заказов пока нет.</p>")
    total = sum(float(o["amount"] or 0) for o in rows)
    paid = sum(order_paid(o["id"]) for o in rows)
    body = f"<h2>{_html.escape(c['name'])}</h2><p class='mute'>Заказов: {len(rows)} · Сумма: {money(total)} · Оплачено: {money(paid)} · Остаток: {money(total-paid)}</p>"
    body += "<table><tr><th>№</th><th>Заказ</th><th>Статус</th><th>Срок</th><th>Сумма</th><th></th></tr>"
    for o in rows:
        body += (f"<tr><td>{o['id']}</td><td>{_html.escape(o['title'])}</td><td>{_html.escape(o['status'])}</td>"
                 f"<td>{_html.escape(o['deadline'] or '—')}</td><td>{money(o['amount'])}</td><td>"
                 + (f"<a href='{url_for('client_view', token=o['share_token'])}'>Открыть</a>" if o["share_token"] else "—") + "</td></tr>")
    body += "</table>"
    return simple_page("Личный кабинет", body)

# --- календарь загрузки ---
@app.route("/calendar")
def calendar_page():
    mgr = is_mgr()
    mon = request.args.get("m") or date.today().strftime("%Y-%m")
    try: first = datetime.strptime(mon + "-01", "%Y-%m-%d").date()
    except ValueError: first = date.today().replace(day=1); mon = first.strftime("%Y-%m")
    nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    prev_m = (first - timedelta(days=1)).replace(day=1)
    where, args = ("1=1", []) if mgr else ("assignee_id=?", [g.user["id"]])
    rows = db().execute(f"SELECT * FROM orders WHERE archived=0 AND {where} AND deadline IS NOT NULL AND deadline<>''", args).fetchall()
    by_day = {}
    for o in rows:
        try: d = date.fromisoformat(o["deadline"])
        except ValueError: continue
        if d.year == first.year and d.month == first.month: by_day.setdefault(d.day, []).append(o)
    names = {u["id"]: u["full_name"] for u in db().execute("SELECT id, full_name FROM users")}
    start_pad = (first.weekday()) % 7
    total_days = (nxt - first).days
    cells = [""] * start_pad + [str(i) for i in range(1, total_days + 1)]
    while len(cells) % 7: cells.append("")
    body = (f"<div class='bar'><a href='{url_for('calendar_page', m=prev_m.strftime('%Y-%m'))}'>‹ {prev_m.strftime('%m.%Y')}</a>"
            f"<b>{first.strftime('%m.%Y')}</b><a href='{url_for('calendar_page', m=nxt.strftime('%Y-%m'))}'>{nxt.strftime('%m.%Y')} ›</a></div>"
            "<table class='cal'><tr>" + "".join(f"<th>{d}</th>" for d in ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")) + "</tr><tr>")
    for i, cell in enumerate(cells):
        if i and i % 7 == 0: body += "</tr><tr>"
        if not cell: body += "<td class='empty'></td>"; continue
        todays = by_day.get(int(cell), [])
        items = "".join(f"<a class='ev {'late' if date(first.year, first.month, int(cell)) < date.today() and o['status'] != 'Выполнен' else ''}' href='{url_for('order', oid=o['id'])}'>№{o['id']} {_html.escape(o['title'])}" + (f"<br><span>{_html.escape(names.get(o['assignee_id'], ''))}</span>" if o['assignee_id'] else "") + "</a>" for o in todays)
        body += f"<td><b>{cell}</b>{items}</td>"
    body += "</tr></table>"
    load = {}
    for o in rows:
        if o["assignee_id"]: load[o["assignee_id"]] = load.get(o["assignee_id"], 0) + 1
    body += "<h2>Загрузка исполнителей (в месяце)</h2><ul>" + "".join(f"<li>{_html.escape(names.get(k, str(k)))} — {v}</li>" for k, v in sorted(load.items(), key=lambda x: -x[1])) + "</ul>"
    return simple_page("Календарь сроков", body, "table.cal{table-layout:fixed;border-collapse:collapse;width:100%}table.cal td,table.cal th{border:1px solid #ccd5cf;padding:4px;vertical-align:top;height:96px;font-size:12px}table.cal td b{display:block;margin-bottom:4px}.ev{display:block;background:#e6f0ec;border-radius:4px;padding:2px 4px;margin:2px 0;font-size:11px;color:#0f766e;text-decoration:none}.ev span{color:#64748b}.ev.late{background:#f8e6e1;color:#b4472f}.bar{display:flex;gap:16px;align-items:center;margin:12px 0}.bar b{font-size:18px}td.empty{background:#f7f9f8}")

# --- отчёты и экспорт ---
@app.route("/reports")
@manager_only
def reports_page():
    orders = db().execute("SELECT * FROM orders WHERE archived=0").fetchall()
    pay = db().execute("SELECT p.*, o.title otitle, o.client oclient FROM payments p JOIN orders o ON o.id=p.order_id ORDER BY p.id DESC").fetchall()
    total_amount = sum(float(o["amount"] or 0) for o in orders)
    total_paid = sum(float(p["amount"] or 0) for p in pay)
    debt = total_amount - total_paid
    avg_check = total_amount / len(orders) if orders else 0
    rate = hourly_rate()
    total_seconds = sum(order_seconds(o["id"]) for o in orders)
    cost = total_seconds / 3600 * rate
    sources = {}
    for o in orders:
        nm = o["source"] or "Не указан"
        sources[nm] = sources.get(nm, 0) + 1
    months = {}
    for p in pay:
        m = (p["created"] or "")[:7]
        months[m] = months.get(m, 0) + float(p["amount"] or 0)
    clients = {}
    for o in orders:
        nm = o["client"] or "Без клиента"
        clients[nm] = clients.get(nm, 0) + float(o["amount"] or 0)
    top = sorted(clients.items(), key=lambda x: -x[1])[:10]
    body = ("<div class='kpi'><div><span>Сумма заказов</span><b>" + money(total_amount) + "</b></div>"
            "<div><span>Оплачено</span><b>" + money(total_paid) + "</b></div>"
            "<div><span>Долг</span><b>" + money(debt) + "</b></div>"
            "<div><span>Средний чек</span><b>" + money(avg_check) + "</b></div>"
            "<div><span>Часы по таймерам</span><b>" + f"{total_seconds/3600:.1f} ч" + "</b></div>"
            + ("<div><span>Себестоимость</span><b>" + money(cost) + "</b></div><div><span>Маржа</span><b>" + money(total_amount - cost) + "</b></div>" if rate else "")
            + "</div>"
            "<h2>Источники заказов</h2><table><tr><th>Источник</th><th>Заказов</th></tr>")
    body += "".join(f"<tr><td>{_html.escape(k)}</td><td>{v}</td></tr>" for k, v in sorted(sources.items(), key=lambda x: -x[1])) + "</table>"
    body += "<h2>Поступления по месяцам</h2><table><tr><th>Месяц</th><th>Сумма</th></tr>"
    for m in sorted(months, reverse=True)[:12]: body += f"<tr><td>{m}</td><td>{money(months[m])}</td></tr>"
    body += "</table><h2>Топ клиентов по сумме</h2><table><tr><th>Клиент</th><th>Сумма</th></tr>"
    for n, s in top: body += f"<tr><td>{_html.escape(n)}</td><td>{money(s)}</td></tr>"
    body += "</table>"
    body += ("<h2>Экспорт</h2><p><a href='/export/orders.csv'>Заказы (CSV/Excel)</a> · "
             "<a href='/export/payments.csv'>Платежи (CSV/Excel)</a></p>")
    body += "<h2>Последние платежи</h2><table><tr><th>Когда</th><th>Заказ</th><th>Сумма</th><th>Примечание</th></tr>"
    for p in pay[:20]:
        body += f"<tr><td>{_html.escape(p['created'] or '')}</td><td>№{p['order_id']} {_html.escape(p['otitle'] or '')}</td><td>{money(p['amount'])}</td><td>{_html.escape(p['note'] or '')}</td></tr>"
    body += "</table>"
    return simple_page("Отчёты", body, "table{margin-bottom:18px}.kpi{display:flex;gap:12px;flex-wrap:wrap;margin:12px 0}.kpi div{flex:1;min-width:180px;background:#fff;border:1px solid #ccd5cf;border-radius:8px;padding:14px}.kpi span{display:block;color:#64748b;font-size:13px}.kpi b{font-size:22px}")

def csv_response(rows, header, name):
    import csv, io
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(header)
    for r in rows: w.writerow(r)
    data = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return send_file(io.BytesIO(data), mimetype="text/csv; charset=utf-8", as_attachment=True, download_name=name)

@app.route("/export/orders.csv")
@manager_only
def export_orders_csv():
    rows = db().execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
    data = [(o["id"], o["title"], o["client"] or "", o["status"], o["deadline"] or "", o["created"] or "", float(o["amount"] or 0), order_paid(o["id"])) for o in rows]
    return csv_response(data, ["№", "Заказ", "Клиент", "Статус", "Срок", "Создан", "Сумма", "Оплачено"], "orders.csv")

@app.route("/export/payments.csv")
@manager_only
def export_payments_csv():
    rows = db().execute("SELECT p.*, o.title otitle FROM payments p JOIN orders o ON o.id=p.order_id ORDER BY p.id DESC").fetchall()
    data = [(p["id"], p["order_id"], p["otitle"], p["amount"], p["note"] or "", p["who"] or "", p["created"] or "") for p in rows]
    return csv_response(data, ["ID", "Заказ", "Название", "Сумма", "Примечание", "Кто", "Когда"], "payments.csv")

# --- массовые действия с заказами ---
@app.route("/orders/bulk", methods=["POST"])
@manager_only
def orders_bulk():
    ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
    action = request.form.get("action", "")
    if not ids: flash("Ничего не выбрано"); return redirect(url_for("index"))
    if action == "archive":
        done = 0
        for oid in ids:
            try: archive_order(oid, "manual"); done += 1
            except Exception: pass
        flash(f"В архив отправлено: {done}")
        return back_to(url_for("index"))
    if action == "status":
        s = request.form.get("status", "")
        if s not in STATUSES:
            flash("Неизвестный статус"); return back_to(url_for("index"))
        field, value, done = "status", s, f"Статус «{s}» установлен"
    elif action == "assign":
        a = request.form.get("assignee", "")
        field, value, done = "assignee_id", int(a) if a.isdigit() else None, "Исполнитель назначен"
    else:
        flash("Неизвестное действие"); return back_to(url_for("index"))
    for oid in ids:
        db().execute(f"UPDATE orders SET {field}=?, updated_at=? WHERE id=?", (value, iso_now(), oid))
    db().commit(); flash(f"{done}: {len(ids)}")
    return back_to(url_for("index"))

# --- сравнение версий файла ---
@app.route("/file/<int:fid>/compare")
@manager_only
def compare_versions(fid):
    r, o, p = file_path(fid)
    vs = db().execute("SELECT * FROM file_versions WHERE file_id=? ORDER BY version DESC", (fid,)).fetchall()
    if not vs:
        return simple_page("Сравнение версий", f"<p class='mute'>У файла «{_html.escape(r['name'])}» нет сохранённых версий: версия появляется при повторной загрузке файла с тем же именем.</p>")
    items = [(0, r["name"], "текущая")] + [(v["id"], v["name"], f"v{v['version']} · {v['uploaded']}") for v in vs]
    def opts(sel):
        try: sel = int(sel)
        except (TypeError, ValueError): sel = 0
        return "".join(f"<option value='{i}' {'selected' if i == sel else ''}>{_html.escape(lbl)} ({_html.escape(nm)})</option>" for i, nm, lbl in items)
    a = request.args.get("a", "0"); b = request.args.get("b", str(items[1][0]))
    def src(i): return url_for("file_view", fid=fid) if i == "0" else url_for("version_image", fid=fid, vid=int(i))
    body = (f"<form method='get' class='row'><select name='a'>{opts(a)}</select><select name='b'>{opts(b)}</select><button>Сравнить</button></form>"
            f"<div class='cmp'><figure><figcaption>Версия A</figcaption><img src='{src(a)}' alt=''></figure>"
            f"<figure><figcaption>Версия B</figcaption><img src='{src(b)}' alt=''></figure></div>"
            f"<p class='mute'>Если файл не изображение, откроется его карточка или скачивание.</p>")
    return simple_page(f"Сравнение версий: {r['name']}", body, ".row{display:flex;gap:8px;margin:12px 0}select,button{padding:8px}.cmp{display:flex;gap:12px;flex-wrap:wrap}.cmp figure{flex:1;min-width:280px;margin:0;background:#fff;border:1px solid #ccd5cf;border-radius:8px;padding:8px}.cmp img{width:100%;height:auto;display:block}.cmp figcaption{font-size:13px;color:#64748b;margin-bottom:6px}")

@app.route("/file/<int:fid>/version/<int:vid>/img")
def version_image(fid, vid):
    if not is_mgr(): abort(403)
    v = db().execute("SELECT * FROM file_versions WHERE id=? AND file_id=?", (vid, fid)).fetchone() or abort(404)
    p = Path(v["path"])
    if not p.exists(): abort(404)
    return send_file(p)

# --- быстрые ответы и поиск ---
@app.route("/quick-reply/add", methods=["POST"])
@manager_only
def quick_reply_add():
    text = (request.form.get("text") or "").strip()
    if text:
        db().execute("INSERT INTO quick_replies(text,created) VALUES(?,?)", (text, iso_now())); db().commit()
    return back_to(url_for("index"))

@app.route("/quick-reply/<int:qid>/delete", methods=["POST"])
@manager_only
def quick_reply_delete(qid):
    db().execute("DELETE FROM quick_replies WHERE id=?", (qid,)); db().commit()
    return back_to(url_for("index"))

@app.route("/api/search")
def api_search():
    if not getattr(g, "user", None): return {"items": []}
    q = (request.args.get("q") or "").strip()
    if len(q) < 2: return {"items": []}
    like = f"%{q}%"
    items = []
    mgr = is_mgr()
    where = "" if mgr else " AND assignee_id=?"
    args = [like, like, like] + ([] if mgr else [g.user["id"]])
    for o in db().execute(f"SELECT id,title,client FROM orders WHERE archived=0 AND (title LIKE ? OR client LIKE ? OR CAST(id AS TEXT) LIKE ?){where} ORDER BY id DESC LIMIT 8", args).fetchall():
        items.append({"label": f"№{o['id']} {o['title']}", "hint": o["client"] or "", "url": url_for("order", oid=o["id"])})
    if mgr:
        for c in db().execute("SELECT id,name FROM clients WHERE name LIKE ? OR phone LIKE ? ORDER BY name LIMIT 5", (like, like)).fetchall():
            items.append({"label": c["name"], "hint": "клиент", "url": url_for("client", cid=c["id"])})
        for u in db().execute("SELECT id,full_name FROM users WHERE full_name LIKE ? LIMIT 3", (like,)).fetchall():
            items.append({"label": u["full_name"], "hint": "сотрудник", "url": url_for("users")})
    return {"items": items}

# --- бэкап: проверка и облачная копия ---
def verify_backup(p):
    try:
        with zipfile.ZipFile(p) as zf:
            names = zf.namelist()
            if "orders.db" not in names: return False, "в архиве нет orders.db"
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                zf.extract("orders.db", td)
                with sqlite3.connect(Path(td) / "orders.db") as c:
                    if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok": return False, "база внутри повреждена"
        return True, "база целая"
    except Exception as e:
        return False, str(e)

@app.route("/backups/verify", methods=["POST"])
@manager_only
def backups_verify():
    res = []
    for p in sorted(BACKUP_DIR.glob("*.zip"), key=lambda x: x.stat().st_mtime, reverse=True)[:10]:
        ok, msg = verify_backup(p)
        res.append(f"{p.name}: {'OK' if ok else 'ОШИБКА'} ({msg})")
    flash("Проверка снимков: " + ("; ".join(res) if res else "снимков нет"))
    return redirect(url_for("backups_page"))

@app.route("/backups/cloud", methods=["POST"])
@manager_only
def backups_cloud():
    dest = Path((request.form.get("path") or cfg("BACKUP_CLOUD_DIR", "")).strip())
    if not str(dest) or not dest.is_absolute():
        flash("Укажите полный путь к папке облачной копии"); return redirect(url_for("backups_page"))
    zips = sorted(BACKUP_DIR.glob("*.zip"), key=lambda x: x.stat().st_mtime, reverse=True)
    if not zips: flash("Сначала сделайте снимок"); return redirect(url_for("backups_page"))
    try:
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(zips[0], dest / zips[0].name)
        st = load_settings(); st["BACKUP_CLOUD_DIR"] = str(dest); save_settings(st)
        flash(f"Снимок {zips[0].name} скопирован в {dest}")
    except OSError as e:
        flash(f"Не удалось скопировать: {e}")
    return redirect(url_for("backups_page"))

SIMPLE_CSS = """
body{font-family:system-ui,'Segoe UI',sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#0f172a;background:#f4f6f8;line-height:1.5}
a{color:#0f766e}h1{font-size:22px}h2{font-size:17px;margin-top:22px}.mute{color:#64748b;font-size:13px}
input,select,textarea,button{font:inherit}button{background:#0f766e;color:#fff;border:0;border-radius:6px;padding:8px 14px;cursor:pointer}
table{border-collapse:collapse;width:100%;margin:8px 0}th,td{border:1px solid #ccd5cf;padding:8px;text-align:left}
"""

def simple_page(title, body, css=""):
    msgs = "".join(f"<div class='flash'>{_html.escape(m)}</div>" for m in get_flashed_messages())
    return ("<!doctype html><html lang='ru'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{_html.escape(title)}</title><style>{SIMPLE_CSS}{css}</style></head><body>"
            f"<p><a href='{url_for('index')}'>&larr; К заказам</a></p><h1>{_html.escape(title)}</h1>{msgs}{body}</body></html>")

# ---------- оформление ----------
PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>{{ (section ~ ' — ') if section }}Панель заказов</title>
<link rel="manifest" href="/manifest.webmanifest"><meta name="theme-color" content="#0f766e">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="default">
<link rel="apple-touch-icon" href="/icon-192.png">
<style>
:root{--bg:#f4f6f8;--panel:#ffffff;--ink:#0f172a;--mute:#64748b;--line:#e2e8f0;--accent:#0f766e;--accent-2:#14b8a6;--accent-ink:#ffffff;--warn:#dc2626;--warn-bg:#fee2e2;--soon:#b45309;--soon-bg:#fef3c7;--radius:12px;--radius-sm:8px;--shadow:0 1px 2px rgba(15,23,42,.06),0 4px 12px rgba(15,23,42,.04);--shadow-lg:0 8px 24px rgba(15,23,42,.10);--ring:0 0 0 3px rgba(15,118,110,.25)}
@media(prefers-color-scheme:dark){:root{--bg:#0b1220;--panel:#111827;--ink:#e5e7eb;--mute:#94a3b8;--line:#1f2937;--accent:#2dd4bf;--accent-2:#5eead4;--accent-ink:#042f2e;--warn:#f87171;--warn-bg:#450a0a;--soon:#fbbf24;--soon-bg:#422006;--radius:12px;--radius-sm:8px;--shadow:0 1px 2px rgba(0,0,0,.4),0 4px 12px rgba(0,0,0,.3);--shadow-lg:0 8px 24px rgba(0,0,0,.5);--ring:0 0 0 3px rgba(45,212,191,.25)}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 "Inter","Segoe UI",system-ui,-apple-system,sans-serif;-webkit-font-smoothing:antialiased}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
header{position:sticky;top:0;z-index:30;background:color-mix(in srgb,var(--panel) 88%,transparent);backdrop-filter:saturate(140%) blur(10px);border-bottom:1px solid var(--line);padding:12px 24px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header h1{font-size:18px;margin:0}header .me{margin-left:auto;font-size:14px}
main{max-width:1180px;margin:0 auto;padding:24px}
.narrow{max-width:380px;margin:60px auto}
.flash{background:var(--panel);border-left:4px solid var(--accent);padding:12px 16px;margin-bottom:16px;border-radius:var(--radius-sm);box-shadow:var(--shadow)}
.alert{padding:10px 14px;border-radius:5px;margin-bottom:8px;font-size:14px}
.alert.late{background:var(--warn-bg);color:var(--warn)}.alert.soon{background:var(--soon-bg);color:var(--soon)}
.tabs{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}
.tab{padding:6px 12px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--ink);font-size:14px}
.tab.on{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}.tab b{margin-left:6px;opacity:.7}
.alerts{margin-bottom:12px}.alerts>summary{cursor:pointer;background:var(--panel);border:1px solid var(--line);border-radius:5px;padding:9px 14px;font-size:14px}.alerts[open]>summary{margin-bottom:8px}.alerts .late-t{color:var(--warn);font-weight:600}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}.filters input,.filters select{width:auto;flex:1;min-width:140px}.filters button{margin:0;flex:none}.filters a{align-self:center;font-size:13px}
.stform{display:flex;gap:4px;align-items:center;margin-top:6px}.stform select{width:auto;padding:3px 6px;font-size:12px}.stform button{margin:0;padding:3px 8px;font-size:12px}
.nf a{display:inline-block;color:var(--mute);white-space:nowrap}.nf a{margin-right:8px}.nf a:hover{color:var(--accent)}
.dlg{border:1px solid var(--line);border-radius:var(--radius);padding:20px;background:var(--panel);color:var(--ink);width:min(460px,92vw);max-height:90vh;overflow:auto;box-shadow:var(--shadow-lg)}
.dlg::backdrop{background:rgba(0,0,0,.45)}
.dlg form{margin:0}.dlg .dlg-h{display:flex;align-items:center;gap:10px;margin-bottom:4px}.dlg .dlg-h h2{margin:0}
.dlg-x{margin:0 0 0 auto;padding:3px 9px;background:transparent;color:var(--mute);border:1px solid var(--line);font-weight:400}
.tabs .newbtn{margin:0 0 0 auto;padding:6px 12px;font-size:14px}
.grid{display:grid;grid-template-columns:1fr 340px;gap:24px;align-items:start}
.grid.one{grid-template-columns:1fr}
@media(max-width:860px){.grid{grid-template-columns:1fr}}
.box{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:20px;margin-bottom:20px;box-shadow:var(--shadow)}
.box h2{font-size:17px;margin:0 0 14px;font-weight:600;letter-spacing:-.01em}
table{width:100%;border-collapse:separate;border-spacing:0}
.client-group td{background:var(--panel,#f4f6f4);font-size:13px;padding:6px 10px;border-top:2px solid var(--line,#d9e0dc)}
th,td{text-align:left;padding:11px 10px;border-bottom:1px solid var(--line);vertical-align:top}th{font-size:12px;color:var(--mute);font-weight:600;text-transform:uppercase;letter-spacing:.04em;background:var(--panel);position:sticky;top:0}tr:last-child td{border-bottom:0}
tbody tr[data-href]{cursor:pointer}tbody tr[data-href]:hover{background:var(--bg)}
.wrap{overflow-x:auto}
label{display:block;font-size:13px;color:var(--mute);margin:10px 0 4px}
input,select,textarea{width:100%;padding:9px 12px;border:1px solid var(--line);border-radius:var(--radius-sm);background:var(--bg);color:var(--ink);font:inherit;transition:border-color .15s,box-shadow .15s}input:hover,select:hover,textarea:hover{border-color:color-mix(in srgb,var(--accent) 40%,var(--line))}
input:focus,select:focus,textarea:focus,button:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
button{display:inline-block;margin-top:12px;padding:9px 16px;border:0;border-radius:var(--radius-sm);background:var(--accent);color:var(--accent-ink);font:inherit;font-weight:600;cursor:pointer;transition:transform .08s,filter .15s,box-shadow .15s;box-shadow:0 1px 2px rgba(0,0,0,.08)}button:hover{filter:brightness(1.08)}button:active{transform:translateY(1px)}
button.ghost{background:transparent;color:var(--warn);border:1px solid var(--line);margin:0;padding:3px 9px;font-weight:500;font-size:13px}
.st{display:inline-block;padding:2px 9px;border-radius:10px;font-size:12px;border:1px solid var(--line);white-space:nowrap}
.st-Новый{border-color:var(--line);color:var(--mute)}.st-В\\ работе{border-color:var(--accent);color:var(--accent)}
.st-На\\ проверке{border-color:var(--soon);color:var(--soon);background:var(--soon-bg)}.st-Выполнен{background:var(--line);color:var(--ink);border-color:var(--line)}
.due{font-size:12px;display:block}.due.late{color:var(--warn)}.due.soon{color:var(--soon)}
.mute{color:var(--mute);font-size:13px}.empty{color:var(--mute);padding:8px 0}
.path{font-family:Consolas,monospace;font-size:12px;color:var(--mute);word-break:break-all}
.row{display:flex;gap:10px}.row>*{flex:1}.inline{display:flex;gap:6px;margin:0}.inline input{width:140px}.inline button{margin:0;padding:3px 9px}
input[type=checkbox],input[type=radio]{width:auto}.chk{display:flex;gap:8px;align-items:center;color:var(--ink);font-size:14px}
.ph{width:84px;height:84px;object-fit:cover;border-radius:50%;border:1px solid var(--line);flex:none}.ph.sm{width:40px;height:40px}
.cl{display:flex;gap:14px;align-items:flex-start}.star{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
.who{display:flex;gap:10px;align-items:center}
.av-wrap{position:relative;display:inline-block;outline:none;flex:none;cursor:default}
.ini{display:inline-flex;align-items:center;justify-content:center;background:var(--accent);color:var(--accent-ink);font-weight:600}
.ini.none{background:var(--line);color:var(--mute)}
.pop{display:none;position:absolute;left:0;top:46px;z-index:20;width:260px;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:10px 12px;box-shadow:0 6px 20px rgba(0,0,0,.2);font-size:13px;line-height:1.55;white-space:normal;word-break:break-word}
.av-wrap:hover .pop,.av-wrap:focus .pop{display:block}
.burger{margin:0;padding:9px 8px;background:transparent;border:1px solid var(--line);display:flex;flex-direction:column;gap:4px;align-self:center;cursor:pointer}
.burger span{display:block;width:20px;height:2px;background:var(--ink);border-radius:2px}
.burger:hover{background:var(--bg)}
.scrim{position:fixed;inset:0;background:rgba(0,0,0,.35);opacity:0;pointer-events:none;transition:opacity .2s;z-index:40}.scrim.open{opacity:1;pointer-events:auto}
.drawer{position:fixed;top:0;left:0;bottom:0;width:280px;max-width:85vw;background:var(--panel);border-right:1px solid var(--line);transform:translateX(-100%);visibility:hidden;transition:transform .2s,visibility .2s;z-index:50;padding:16px 0;display:flex;flex-direction:column;overflow-y:auto}
.drawer.open{transform:none;visibility:visible}
.drawer a{display:block;padding:11px 20px;color:var(--ink)}.drawer a:hover{background:var(--bg);text-decoration:none}
.drawer a.cur{border-left:3px solid var(--accent);padding-left:17px;color:var(--accent);font-weight:600}
.d-head{padding:4px 20px 14px}.d-sep{height:1px;background:var(--line);margin:8px 0}.d-foot{margin-top:auto;padding:14px 20px 4px;font-size:12px;word-break:break-all}
@media(prefers-reduced-motion:reduce){.drawer,.scrim{transition:none}}
.crumb{border-left:1px solid var(--line);padding-left:16px;font-size:17px}.crumb b{color:var(--accent)}
.pfmenu{position:relative;align-self:center}
.pfbtn{margin:0;padding:6px 12px;background:transparent;color:var(--ink);border:1px solid var(--line);font-weight:600;display:flex;gap:6px;align-items:center;cursor:pointer}
.pfbtn:hover{background:var(--bg)}
.pfpanel{position:absolute;right:0;top:calc(100% + 6px);min-width:230px;background:var(--panel);border:1px solid var(--line);border-radius:6px;box-shadow:0 6px 20px rgba(0,0,0,.2);z-index:30;padding:6px 0}
.pfpanel[hidden]{display:none}
.pfpanel a{display:flex;justify-content:space-between;gap:16px;padding:9px 16px;color:var(--ink)}.pfpanel a:hover{background:var(--bg);text-decoration:none}
.badge{display:inline-block;min-width:22px;padding:0 7px;border-radius:11px;background:var(--line);color:var(--ink);font-size:12px;font-weight:600;text-align:center;line-height:20px}
.badge.warn{background:var(--warn);color:var(--accent-ink)}.badge.ok{background:var(--accent);color:var(--accent-ink)}
.pfc{font-size:13px;white-space:nowrap}.pfc.ok{color:var(--accent)}.pfc.no{color:var(--warn)}
.ovbox{overflow:visible}
@media(max-width:700px){main{padding:12px}.box{padding:12px}header{padding:10px 12px;gap:8px}.me{display:none}.crumb{padding-left:8px;font-size:14px}.ovbox{overflow-x:auto}.pfpanel{min-width:0;max-width:92vw}.taskpop{min-width:0;max-width:92vw}.dlg{width:94vw;padding:14px}.row{flex-direction:column}.inline{flex-wrap:wrap}.filters input,.filters select{min-width:0;flex:1 1 100%}.fhead{flex-direction:column;align-items:stretch}.ftools{margin-left:0;justify-content:flex-start}.thumbs img{height:90px}.smp{width:84px;height:100px}.taskbtn{padding:5px 10px;font-size:13px}.box table{min-width:0} .box{overflow-x:auto}.th-wrap{overflow-x:auto}}
@media(max-width:480px){main{padding:8px}header h1{font-size:16px}.crumb{font-size:13px}table{font-size:12px}th,td{padding:6px 4px}.box{padding:10px}.narrow{margin:20px auto}.tabs .tab{padding:5px 9px;font-size:13px}.badge{font-size:11px}.pfbtn{padding:5px 9px;font-size:13px}}
.thumbs{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0}.thumbs img{height:150px;border:1px solid var(--line);border-radius:4px}
.smp{width:120px;height:150px;object-fit:cover;border:1px solid var(--line);border-radius:4px;flex:none}
.sw{display:flex;gap:6px;margin:6px 0}.sw span{width:22px;height:22px;border-radius:50%;border:1px solid var(--line)}
.run{border-top:1px solid var(--line);padding:12px 0}
[hidden]{display:none!important}
.fhead{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin-bottom:10px}.fhead h2{margin:0}
.ftools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-left:auto}
.ftools input,.ftools select{width:auto;padding:5px 8px;font-size:13px}
.ftools .tl{margin:0;padding:5px 10px;background:transparent;color:var(--ink);border:1px solid var(--line);border-radius:5px;font-size:13px;font-weight:500;cursor:pointer;display:inline-block;text-decoration:none}
.fmode{display:inline-flex}.fmode button{margin:0;padding:4px 9px;background:transparent;color:var(--ink);border:1px solid var(--line);font-size:14px;font-weight:400;border-radius:0;cursor:pointer}
.fmode button:first-child{border-radius:5px 0 0 5px}.fmode button:last-child{border-radius:0 5px 5px 0;border-left:0}.fmode button.on{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
.bulkbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:8px 10px;margin-bottom:10px;position:sticky;top:0;z-index:5}
.bulkbar select{width:auto;padding:5px 8px}.bulkbar button{margin:0;padding:5px 12px;font-size:13px}.bulkbar .plain{background:transparent;color:var(--ink);border:1px solid var(--line)}
.fgrid{display:flex;flex-direction:column;gap:2px;max-height:min(62vh,580px);overflow:auto;overscroll-behavior:contain;scrollbar-gutter:stable;padding-right:4px}
.fsec[data-mode=cards] .fgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px;max-height:min(70vh,680px);align-content:start}
.fitem{position:relative;display:flex;align-items:center;gap:12px;padding:6px 8px;border-radius:6px;border:1px solid transparent}
.fitem:hover,.fitem.picked{background:var(--bg)}.fitem.picked{border-color:var(--accent)}
.fsel{width:auto;flex:none}
.fthumb{width:56px;height:56px;flex:none;border:1px solid var(--line);border-radius:6px;overflow:hidden;display:flex;align-items:center;justify-content:center;background:var(--bg);color:inherit}
.fthumb img{width:100%;height:100%;object-fit:cover;display:block}
.fmeta{display:flex;flex-direction:column;min-width:0;flex:1}.fname{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ink)}
.fact{display:flex;gap:4px;align-items:center;flex:none}
.ib{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;margin:0;padding:0;border:1px solid var(--line);border-radius:5px;background:transparent;color:var(--ink);cursor:pointer;font-size:15px;list-style:none;text-decoration:none}
.ib:hover{background:var(--panel);text-decoration:none}summary.ib::-webkit-details-marker{display:none}
.fmenu{position:relative}.fmenu-list{position:absolute;right:0;top:36px;z-index:20;min-width:240px;background:var(--panel);border:1px solid var(--line);border-radius:6px;box-shadow:0 6px 20px rgba(0,0,0,.2);padding:4px 0}
.fmenu-list form{margin:0}.fmenu-list button{display:block;width:100%;text-align:left;margin:0;padding:8px 14px;background:transparent;color:var(--ink);border:0;border-radius:0;font-weight:400;font-size:14px;cursor:pointer}
.fmenu-list button:hover{background:var(--bg)}.fmenu-list button.danger{color:var(--warn)}
.fsec[data-mode=cards] .fitem{flex-direction:column;align-items:stretch;gap:8px;padding:0 0 10px;border:1px solid var(--line);background:var(--panel)}
.fsec[data-mode=cards] .fitem.picked{border-color:var(--accent)}
.fsec[data-mode=cards] .fthumb{width:100%;height:150px;border:0;border-radius:6px 6px 0 0}
.fsec[data-mode=cards] .fsel{position:absolute;top:8px;left:8px;z-index:2;width:18px;height:18px}
.fsec[data-mode=cards] .fmeta,.fsec[data-mode=cards] .fact{padding:0 10px}.fsec[data-mode=cards] .fact{justify-content:flex-end}
.fico{width:100%;height:100%;display:flex;align-items:center;justify-content:center;background:var(--line)}
.fico b{font-size:11px;padding:3px 6px;border-radius:4px;background:rgba(0,0,0,.55);color:#fff;letter-spacing:.04em}.fsec[data-mode=cards] .fico b{font-size:15px;padding:5px 10px}
.fi-pdf{background:#e7b1a8}.fi-doc{background:#a9c3ea}.fi-sheet{background:#a8d8b5}.fi-slide{background:#f0c796}.fi-archive{background:#c9c9c9}.fi-design{background:#cbb3ea}
.fi-vid{background:#efb3cd}.fi-aud{background:#a8dcd6}.fi-text{background:#c6d0d8}.fi-img{background:#d8d8d8}.fi-other{background:#dcdcdc}
.dropform{margin-top:12px}.drop{border:2px dashed var(--line);border-radius:8px;padding:12px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.drop input[type=file]{width:auto;flex:1;min-width:160px}.drop button{margin:0}
.fsec.dragging{outline:2px dashed var(--accent);outline-offset:2px}.fsec.dragging .drop{border-color:var(--accent);background:var(--bg)}
.prog{flex-basis:100%;display:flex;align-items:center;gap:10px}.prog i{display:block;height:6px;width:0;background:var(--accent);border-radius:3px}.prog span{font-size:12px}
.viewer{position:fixed;inset:0;z-index:100;background:rgba(10,14,12,.93);display:flex;flex-direction:column;color:#eee}
.v-bar{display:flex;gap:12px;align-items:center;padding:10px 16px;background:rgba(0,0,0,.45)}
.v-bar a,.v-bar button{margin:0;padding:6px 12px;background:transparent;color:#eee;border:1px solid #64748b;border-radius:5px;font-size:14px;font-weight:400;cursor:pointer;text-decoration:none}
#v-title{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}.v-sp{flex:1}.v-bar .mute{color:#aaa;white-space:nowrap}
#v-body{flex:1;display:flex;align-items:center;justify-content:center;overflow:auto;padding:10px 64px;min-height:0}
.v-img{max-width:100%;max-height:100%;object-fit:contain;cursor:zoom-in}.v-img.zoom{max-width:none;max-height:none;cursor:zoom-out}
.v-frame{width:100%;height:100%;border:0;background:#fff}.v-media{max-width:100%;max-height:100%}
.v-text{margin:0;max-width:900px;width:100%;max-height:100%;overflow:auto;background:#fff;color:#222;padding:20px;border-radius:6px;white-space:pre-wrap;font:13px/1.5 Consolas,monospace}
.v-msg{color:#ccc;text-align:center}
.v-nav{position:absolute;top:50%;transform:translateY(-50%);margin:0;width:48px;height:72px;font-size:34px;background:rgba(0,0,0,.35);color:#fff;border:0;cursor:pointer;z-index:2;padding:0}.v-prev{left:0}.v-next{right:0}
body.noscroll{overflow:hidden}
@media(max-width:700px){ #v-body{padding:6px 0}.v-nav{width:36px}.fitem .fmeta{max-width:44vw}}
.taskwrap{position:relative;display:inline-block}
.taskbtn{margin:0;padding:6px 12px;background:transparent;color:var(--ink);border:1px solid var(--line);border-radius:6px;font-weight:600;cursor:pointer;display:flex;gap:6px;align-items:center}
.taskbtn:hover{background:var(--bg)}
.taskpop{display:none;position:absolute;right:0;top:calc(100% + 6px);min-width:360px;max-width:560px;max-height:85vh;overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:8px;box-shadow:0 8px 28px rgba(0,0,0,.25);z-index:30;padding:12px 14px;font-size:13px;line-height:1.5}
.taskwrap:hover .taskpop,.taskwrap:focus-within .taskpop,.taskwrap.pinned .taskpop{display:block}
.taskwrap.closed .taskpop{display:none !important}
.taskpin{padding:0 6px;font-size:12px;background:transparent;border:1px solid var(--line);border-radius:4px;cursor:pointer;color:var(--mute)}.taskpin.on{color:var(--accent);border-color:var(--accent)}
.tclose{padding:0 6px;font-size:12px;background:transparent;border:1px solid var(--line);border-radius:4px;cursor:pointer;color:var(--mute)}
.taskbox.collapsed{display:none}
.moneycards{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}.moneycards>div{flex:1;min-width:90px;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:8px}.moneycards b{display:block;font-size:16px}
.bulkbar2{display:flex;gap:8px;flex-wrap:wrap;align-items:center;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:8px 10px;margin-bottom:10px}.bulkbar2 select{width:auto;padding:5px 8px}.bulkbar2 button{margin:0;padding:5px 12px;font-size:13px}
#cmdk-list a{display:block;padding:9px 12px;color:var(--ink);border-radius:6px}#cmdk-list a:hover{background:var(--bg);text-decoration:none}#cmdk-list small{color:var(--mute)}
.fsec.collapsed .sec-body,.collapsible.collapsed .sec-body{display:none}
.collapse-btn{background:transparent;border:0;cursor:pointer;font-size:16px;line-height:1;padding:0 6px;color:var(--mute);flex:0 0 auto;min-width:18px;text-align:center}
.collapse-btn:hover{color:var(--ink)}
</style></head><body>
{% if user %}<header>
<button type="button" class="burger" id="burger" aria-label="Меню" aria-expanded="false" aria-controls="drawer"><span></span><span></span><span></span></button>
<h1><a href="{{ url_for('index') }}" style="color:inherit">Панель заказов</a></h1><span class="mute">v{{ APP_VERSION }}</span>
{% if section %}<span class="crumb" aria-label="Открытый раздел">{% if section_parent %}<a href="{{ section_parent[1] }}">{{ section_parent[0] }}</a> <span class="mute">›</span> {% endif %}<b aria-current="page">{{ section }}</b></span>{% endif %}
<span class="me">{{ user.full_name }} · {{ ROLES[user.role] }}</span>
<a href="{{ url_for('notifications_page') }}" class="ib" title="Уведомления" style="position:relative;margin-left:6px">🔔{% if notif_count %}<span class="badge warn" style="position:absolute;top:-6px;right:-6px;min-width:16px;padding:0 4px;font-size:10px;line-height:16px">{{ notif_count }}</span>{% endif %}</a>
<div class="pfmenu"><button type="button" class="pfbtn" id="pfbtn" aria-expanded="false" aria-controls="pfpanel">Портфолио{% if pf.missing %} <span class="badge warn">{{ pf.missing }}</span>{% endif %} ▾</button>
  <div class="pfpanel" id="pfpanel" hidden>
    <a href="{{ url_for('portfolio_page', tab='missing') }}"><span>Не загружено</span><span class="badge warn">{{ pf.missing }}</span></a>
    <a href="{{ url_for('portfolio_page', tab='done') }}"><span>Загружено</span><span class="badge ok">{{ pf.done }}</span></a>
    <a href="{{ url_for('portfolio_page', tab='all') }}"><span>Все заказы</span><span class="badge">{{ pf.total }}</span></a>
  </div></div></header>
<div class="scrim" id="scrim"></div>
<nav class="drawer" id="drawer" aria-label="Главное меню" aria-hidden="true">
  <div class="d-head"><b>{{ user.full_name }}</b><br><span class="mute">{{ ROLES[user.role] }}</span></div>
  <a href="{{ url_for('index') }}" class="{{ 'cur' if request.endpoint in ('index', 'order') }}">Заказы</a>
  <a href="{{ url_for('calendar_page') }}" class="{{ 'cur' if request.endpoint == 'calendar_page' }}">Календарь</a>
  <a href="{{ url_for('tasks_page') }}" class="{{ 'cur' if request.endpoint == 'tasks_page' }}">Задачи{% if tasks_open %} <span class="badge warn">{{ tasks_open }}</span>{% endif %}</a>
  <a href="{{ url_for('notifications_page') }}" class="{{ 'cur' if request.endpoint == 'notifications_page' }}">Уведомления{% if notif_count %} <span class="badge warn">{{ notif_count }}</span>{% endif %}</a>
  <a href="{{ url_for('portfolio_page') }}" class="{{ 'cur' if request.endpoint == 'portfolio_page' }}">Портфолио{% if pf.missing %} <span class="badge warn">{{ pf.missing }}</span>{% endif %}</a>
  <a href="{{ url_for('archive_page') }}" class="{{ 'cur' if request.endpoint == 'archive_page' }}">Архив{% if pf.archived %} <span class="badge">{{ pf.archived }}</span>{% endif %}</a>
  {% if user.role == 'manager' %}
  <a href="{{ url_for('clients') }}" class="{{ 'cur' if request.endpoint in ('clients', 'client') and not request.args.get('regular') }}">Клиенты</a>
  <a href="{{ url_for('clients', regular=1) }}" class="{{ 'cur' if request.endpoint == 'clients' and request.args.get('regular') }}">★ Постоянные клиенты</a>
  <div class="d-sep"></div>
  <a href="{{ url_for('users') }}" class="{{ 'cur' if request.endpoint == 'users' }}">Сотрудники</a>
  <a href="{{ url_for('backups_page') }}" class="{{ 'cur' if request.endpoint == 'backups_page' }}">Снимки</a>
  <a href="{{ url_for('templates_page') }}" class="{{ 'cur' if request.endpoint == 'templates_page' }}">Шаблоны</a>
  <a href="{{ url_for('reports_page') }}" class="{{ 'cur' if request.endpoint == 'reports_page' }}">Отчёты</a>
  <a href="{{ url_for('services_page') }}" class="{{ 'cur' if request.endpoint == 'services_page' }}">Услуги и цены</a>
  <a href="{{ url_for('trash_page') }}" class="{{ 'cur' if request.endpoint == 'trash_page' }}">Корзина</a>
  <a href="{{ url_for('audit_page') }}" class="{{ 'cur' if request.endpoint == 'audit_page' }}">Журнал</a>
  <a href="{{ url_for('settings_page') }}" class="{{ 'cur' if request.endpoint == 'settings_page' }}">Настройки</a>
  <a href="{{ url_for('agent_page') }}" class="{{ 'cur' if request.endpoint == 'agent_page' }}">ИИ-агент</a>
  <a href="{{ url_for('update_page') }}" class="{{ 'cur' if request.endpoint == 'update_page' }}">Обновление</a>
  {% endif %}
  <div class="d-sep"></div>
  <a href="{{ url_for('logout') }}">Выйти</a>
  <div class="d-foot mute">📁 {{ root }}<br>Версия {{ APP_VERSION }}</div>
</nav>
<script>
(function(){var b=document.getElementById('burger'),d=document.getElementById('drawer'),s=document.getElementById('scrim');
function set(o){d.classList.toggle('open',o);s.classList.toggle('open',o);b.setAttribute('aria-expanded',o);d.setAttribute('aria-hidden',!o);
 if(o)d.querySelector('a').focus();else if(d.contains(document.activeElement))b.focus()}
b.onclick=function(){set(!d.classList.contains('open'))};s.onclick=function(){set(false)};
document.addEventListener('keydown',function(e){if(e.key==='Escape')set(false)})})();
(function(){var b=document.getElementById('pfbtn'),p=document.getElementById('pfpanel');
function tog(o){p.hidden=!o;b.setAttribute('aria-expanded',o)}
b.onclick=function(e){e.stopPropagation();tog(p.hidden)};
document.addEventListener('click',function(e){if(!p.hidden&&!p.contains(e.target))tog(false)});
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&!p.hidden){tog(false);b.focus()}})})();
</script>{% endif %}
<main>
{% for m in get_flashed_messages() %}<div class="flash">{{ m }}</div>{% endfor %}

{% macro avatar(c) %}{% if c %}<span class="av-wrap" tabindex="0">
  {% if c.photo %}<img class="ph sm" src="{{ url_for('client_photo', cid=c.id) }}" alt="">{% else %}<span class="ph sm ini">{{ c.name[:1]|upper }}</span>{% endif %}
  <span class="pop"><b>{{ c.name }}</b>{% if c.regular %} <span class="st star">★ Постоянный</span>{% endif %}
  {% if user.role == 'manager' %}{% if c.phone %}<br>📞 {{ c.phone }}{% endif %}{% if c.email %}<br>✉ {{ c.email }}{% endif %}{% if c.telegram %}<br>Telegram: {{ c.telegram }}{% endif %}{% if c.whatsapp %}<br>WhatsApp: {{ c.whatsapp }}{% endif %}{% if c.notes %}<br><i class="mute">{{ c.notes[:120] }}</i>{% endif %}{% endif %}</span></span>
{% else %}<span class="ph sm ini none" title="Клиент не указан">?</span>{% endif %}{% endmacro %}
{% if view in ('login', 'setup') %}
<form class="box narrow" method="post">
  <h2>{{ 'Вход' if view == 'login' else 'Первый запуск: создайте менеджера' }}</h2>
  {% if view == 'setup' %}<label>Имя</label><input name="full_name">{% endif %}
  <label>Логин</label><input name="username" required autofocus>
  <label>Пароль{{ ' (от 6 символов)' if view == 'setup' }}</label><input type="password" name="password" required>
  <button>{{ 'Войти' if view == 'login' else 'Создать' }}</button>
  {% if view == 'login' %}<p class="mute" style="margin-bottom:0">Нужен дизайн? <a href="/brief">Оставить заявку</a></p>{% endif %}
</form>
<details class="box narrow" style="margin-top:12px">
  <summary style="cursor:pointer">📁 Папка хранилища: <b>{{ root }}</b></summary>
  <form method="post" action="{{ url_for('login_storage') }}" style="margin-top:10px">
    <label>Полный путь к папке с orders.db</label>
    <div class="row"><input id="stpath" name="path" value="{{ root }}" placeholder="J:/Заказы">
      <button type="button" id="stbrowse" class="ghost" style="display:none;flex:none">Обзор…</button>
      <button style="flex:none">Открыть</button></div>
  </form>
  <p class="mute" style="margin-bottom:0">Если в папке нет orders.db, создастся новая база и будет предложено создать менеджера.</p>
</details>
<script>
var stb=document.getElementById('stbrowse');
function showSt(){if(window.pywebview&&window.pywebview.api&&stb)stb.style.display='inline-block'}
window.addEventListener('pywebviewready',showSt);showSt();
if(stb)stb.onclick=async function(){var r=await window.pywebview.api.pick_folder();if(r)document.getElementById('stpath').value=r};
</script>

{% elif view == 'users' %}
<div class="grid">
  <div class="box wrap"><h2>Сотрудники</h2>
    <table><tr><th>Имя</th><th>Логин</th><th>Роль</th><th>Новый пароль</th><th></th></tr>
    {% for r in rows %}<tr><td><form class="inline" method="post" action="{{ url_for('user_name', uid=r.id) }}"><input name="name" value="{{ r.full_name }}" style="width:120px"><button>✓</button></form></td><td>{{ r.username }}</td><td>{{ ROLES[r.role] }}</td>
      <td><form class="inline" method="post" action="{{ url_for('user_password', uid=r.id) }}"><input type="password" name="password" placeholder="от 6 символов"><button>Сменить</button></form></td>
      <td>{% if r.id != user.id %}<form method="post" action="{{ url_for('user_delete', uid=r.id) }}" onsubmit="return confirm('Удалить сотрудника?')"><button class="ghost">Удалить</button></form>{% endif %}</td></tr>{% endfor %}</table></div>
  <form class="box" method="post" action="{{ url_for('user_add') }}"><h2>Новый сотрудник</h2>
    <label>Имя</label><input name="full_name"><label>Логин</label><input name="username" required>
    <label>Пароль</label><input type="password" name="password" required>
    <label>Роль</label><select name="role"><option value="executor">Исполнитель</option><option value="manager">Менеджер</option><option value="viewer">Наблюдатель (только чтение)</option></select>
    <button>Добавить</button></form>
</div>

{% elif view == 'settings' %}
{% if done %}<div class="box"><div class="alert soon">Настройки сохранены. Программа перезапустится через пару секунд.</div></div>
{% else %}
<div class="grid"><div class="box"><h2>Имя</h2>
  <p class="mute">Текущее имя: <b>{{ user.full_name }}</b></p>
  <form method="post" action="{{ url_for('user_name', uid=user.id) }}" class="row" style="align-items:end;margin-top:12px">
    <div style="flex:1"><label>Новое имя</label><input name="name" value="{{ user.full_name }}" required></div>
    <button style="margin:0;flex:none">Сменить</button></form></div>
<div class="box"><h2>Папка хранилища</h2>
  <p class="path" style="font-size:14px;color:var(--ink)">{{ root }}</p>
  <p class="mute">Задана: {{ stor_src }}<br>Свободно на диске: {{ free }}</p>
  {% if note %}<div class="alert late">{{ note }}</div>{% endif %}
  <p class="mute">Выбор запоминается в файле {{ settings_file }} и не сбрасывается при обновлении программы.</p></div>
  <form class="box" method="post" action="{{ url_for('settings_storage') }}" onsubmit="return confirm('Сменить папку хранилища и перезапустить программу?')"><h2>Сменить папку</h2>
    <label>Новая папка (полный путь)</label>
    <div class="row"><input id="path" name="path" placeholder="D:/Заказы" required><button type="button" id="browse" style="display:none;margin:0;flex:none">Обзор…</button></div>
    <label class="chk" style="margin-top:12px"><input type="radio" name="mode" value="copy" checked> Скопировать в неё текущие данные (старая папка останется)</label>
    <label class="chk"><input type="radio" name="mode" value="use"> Использовать как есть (в папке уже лежат данные программы; если там пусто, программа начнёт с нуля)</label>
    <button>Сохранить и перезапустить</button></form></div>
<div class="box"><h2>Доступ с других устройств (Wi-Fi, локальная сеть)</h2>
  <p>Сейчас: {% if net.lan %}<b style="color:var(--accent)">включён</b>{% else %}<b>выключен</b> <span class="mute">(программа открывается только на этом компьютере)</span>{% endif %}
    {% if net.env %}<span class="mute"> · адрес или порт заданы переменной окружения</span>{% endif %}</p>
  {% if net.lan %}<p class="mute">Откройте в браузере телефона, планшета или ноутбука, подключённого к тому же Wi-Fi, один из адресов:</p>
    {% for a in net.addrs %}<p style="margin:4px 0"><code style="font-size:15px">{{ a.url }}</code> <span class="mute">{{ a.note }}</span></p>
    {% else %}<p class="mute">Сетевые адреса не найдены. Подключите компьютер к сети.</p>{% endfor %}{% endif %}
  <form method="post" action="{{ url_for('settings_network') }}" class="row" style="align-items:end;margin-top:12px">
    <div style="flex:none;width:110px"><label>Порт</label><input name="port" value="{{ net.port }}" inputmode="numeric"></div>
    <label class="chk" style="margin:0 0 9px"><input type="checkbox" name="lan" {{ 'checked' if net.lan }}> Разрешить доступ с других устройств в сети</label>
    <button style="margin:0;flex:none">Сохранить и перезапустить</button></form>
  {% if net.lan %}<h2 style="margin-top:20px">Если с телефона не открывается</h2>
    <ul class="mute" style="margin:0 0 10px;padding-left:20px">
      <li>Телефон и компьютер должны быть в одной сети Wi-Fi (не в гостевой). На роутере не должна быть включена «изоляция клиентов».</li>
      <li>Отключите VPN на телефоне и на компьютере на время проверки.</li>
      <li>Сеть Wi-Fi в Windows должна быть «Частной». Правило брандмауэра ниже добавляется только для частных сетей.</li>
      <li>Адрес компьютера в сети может меняться. Чтобы он не менялся, закрепите его за компьютером в настройках роутера (резервирование DHCP).</li></ul>
    {% if net.win and net.local %}<form method="post" action="{{ url_for('settings_firewall') }}"><button>Открыть порт {{ net.port }} в брандмауэре Windows</button></form>
      <p class="mute">Появится запрос Windows на права администратора.</p>{% endif %}
    <p class="mute">Вручную (командная строка от администратора):<br><code>netsh advfirewall firewall add rule name="OrdersPanel" dir=in action=allow protocol=TCP localport={{ net.port }} profile=private,domain</code></p>
  {% endif %}</div>
<div class="box"><h2>Уведомления в Telegram и на почту</h2>
  <p class="mute">Когда заполнено, панель присылает сообщения о новых сообщениях клиента, замечаниях, согласовании файлов, платежах и просроченных сроках. Пустое поле выключает канал.</p>
  <form method="post" action="{{ url_for('settings_notify') }}">
    <div class="row"><div><label>Telegram: токен бота</label><input name="TELEGRAM_BOT_TOKEN" value="{{ st.get('TELEGRAM_BOT_TOKEN','') }}" placeholder="123456:ABC..."></div>
      <div><label>Telegram: chat_id</label><input name="TELEGRAM_CHAT_ID" value="{{ st.get('TELEGRAM_CHAT_ID','') }}" placeholder="-1001234567890"></div></div>
    <label>Почта: SMTP-сервер</label><input name="SMTP_HOST" value="{{ st.get('SMTP_HOST','') }}" placeholder="smtp.yandex.ru">
    <div class="row"><div><label>Порт</label><input name="SMTP_PORT" value="{{ st.get('SMTP_PORT','465') }}"></div>
      <div><label>Логин</label><input name="SMTP_USER" value="{{ st.get('SMTP_USER','') }}"></div>
      <div><label>Пароль</label><input type="password" name="SMTP_PASS" value="" placeholder="{{ 'сохранён' if st.get('SMTP_PASS') else 'не задан' }}"></div></div>
    <div class="row"><div><label>От кого</label><input name="SMTP_FROM" value="{{ st.get('SMTP_FROM','') }}"></div>
      <div><label>Кому</label><input name="SMTP_TO" value="{{ st.get('SMTP_TO','') }}"></div></div>
    <label>Папка облачной копии снимков (полный путь)</label><input name="BACKUP_CLOUD_DIR" value="{{ st.get('BACKUP_CLOUD_DIR','') }}" placeholder="D:/Backup/Заказы">
    <label>Стоимость часа работы, ₽ (для расчёта себестоимости и маржи)</label><input name="HOURLY_RATE" value="{{ st.get('HOURLY_RATE','') }}" placeholder="например, 800">
    <label class="chk"><input type="checkbox" name="clear_smtp_pass"> Удалить сохранённый пароль почты</label>
    <button>Сохранить уведомления</button></form>
  <form method="post" action="{{ url_for('settings_test_notify') }}"><button class="ghost" style="color:var(--ink)">Отправить тестовое сообщение</button></form></div>
<script>
const b=document.getElementById('browse');
function show(){if(window.pywebview&&window.pywebview.api)b.style.display='inline-block'}
window.addEventListener('pywebviewready',show);show();
b.onclick=async()=>{const r=await window.pywebview.api.pick_folder();if(r)document.getElementById('path').value=r};
</script>
{% endif %}

{% elif view == 'agent' %}
{% if not has_pil %}<div class="alert late">Не установлена библиотека Pillow: страницы портфолио нарисовать нельзя. Установите её (pip install pillow) или пересоберите программу через build_exe.bat.</div>{% endif %}
<div class="grid">
<form class="box" method="post" action="{{ url_for('agent_settings_save') }}"><h2>Подключение и настройки</h2>
  <label>Ключ API Anthropic</label>
  <input type="password" name="api_key" autocomplete="off" placeholder="{{ key_mask or 'sk-ant-...' }}">
  <p class="mute">{% if key_env %}Ключ задан переменной окружения ANTHROPIC_API_KEY.{% elif key_mask %}Ключ сохранён ({{ key_mask }}). Оставьте поле пустым, чтобы не менять.{% else %}Ключ создаётся в консоли Claude: platform.claude.com → Settings → API keys. Работа агента оплачивается по тарифам API.{% endif %}</p>
  {% if key_mask and not key_env %}<label class="chk"><input type="checkbox" name="clear_key"> Удалить сохранённый ключ</label>{% endif %}
  <label>Модель</label><input name="model" list="models" value="{{ ag.model }}" required><datalist id="models">{% for m in models %}<option value="{{ m }}">{% endfor %}</datalist>
  <label>Подпись / название студии (появится в портфолио)</label><input name="brand" value="{{ ag.brand }}">
  <label>Общие указания агенту</label><textarea name="brief" rows="4" placeholder="Например: деловой тон, без восклицательных знаков, всегда указывать, что работа выполнена на заказ">{{ ag.brief }}</textarea>
  <div class="row"><div><label>Макс. страниц</label><input type="number" min="1" max="8" name="max_pages" value="{{ ag.max_pages }}"></div>
    <div><label>Макс. изображений</label><input type="number" min="1" max="20" name="max_images" value="{{ ag.max_images }}"></div>
    <div><label>Размер, px (длинная сторона)</label><input type="number" min="800" max="4000" name="long_side" value="{{ ag.long_side }}"></div></div>
  <button>Сохранить</button></form>
<div><div class="box"><h2>Проверка</h2>
  <form method="post" action="{{ url_for('agent_test') }}"><button>Проверить подключение</button></form>
  <p class="mute">Выполнено сборок: {{ usage.runs }} · токенов: {{ usage.tin }} вх. / {{ usage.tout }} исх.<br>Материалы заказа и образцы отправляются в Anthropic API для анализа.</p></div>
  <form class="box" method="post" action="{{ url_for('agent_sample_upload') }}" enctype="multipart/form-data"><h2>Загрузить образец портфолио</h2>
    <label>Название</label><input name="name" placeholder="Например: Лендинги, светлый стиль">
    <label>Файл образца (JPG)</label><input type="file" name="file" accept=".jpg,.jpeg,.png,.webp" required>
    <button>Загрузить и изучить</button></form></div>
</div>
<h2 style="margin:8px 0 12px;font-size:17px">Образцы</h2>
{% for s in samples %}<div class="box"><div class="cl"><img class="smp" src="{{ url_for('agent_sample_image', sid=s.id) }}" alt="">
  <div style="flex:1"><b>{{ s.name }}</b> {% if s.active %}<span class="st star">основной</span>{% endif %} <span class="st">{{ s.label }}</span>
    {% if s.error %}<p style="color:var(--warn);margin:6px 0">{{ s.error }}</p>{% endif %}
    {% if s.profile %}<p style="margin:8px 0">{{ s.profile.summary }}</p>
      <div class="sw">{% for c in s.profile.palette %}<span style="background:{{ c }}" title="{{ c }}"></span>{% endfor %}</div>
      <details><summary class="mute">Что изучил агент</summary><p class="mute">Сетка: {{ s.profile.layout }}<br>Типографика: {{ s.profile.typography }}<br>Текст: {{ s.profile.text_structure }}<br>Изображения: {{ s.profile.image_treatment }}{% if s.profile.tone %}<br>Тон: {{ s.profile.tone }}{% endif %}</p>
        {% if s.profile.rules %}<ul class="mute" style="margin:0;padding-left:20px">{% for r in s.profile.rules %}<li>{{ r }}</li>{% endfor %}</ul>{% endif %}</details>
    {% elif s.measured_list %}<div class="sw">{% for c in s.measured_list %}<span style="background:{{ c }}" title="{{ c }}"></span>{% endfor %}</div>{% endif %}
    <form method="post" action="{{ url_for('agent_sample_notes', sid=s.id) }}"><label>Название</label><input name="name" value="{{ s.name }}">
      <label>Заметки к образцу (что важно повторить)</label><textarea name="notes" rows="2" placeholder="Например: логотип всегда в левом нижнем углу">{{ s.notes or '' }}</textarea>
      <button class="ghost" style="margin-top:8px">Сохранить заметки</button></form>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
      {% if not s.active %}<form method="post" action="{{ url_for('agent_sample_activate', sid=s.id) }}"><button style="margin:0">Сделать основным</button></form>{% endif %}
      <form method="post" action="{{ url_for('agent_sample_study', sid=s.id) }}"><button class="ghost" style="color:var(--ink)">Изучить заново</button></form>
      <form method="post" action="{{ url_for('agent_sample_delete', sid=s.id) }}" onsubmit="return confirm('Удалить образец?')"><button class="ghost">Удалить</button></form></div>
  </div></div></div>
{% else %}<div class="box"><div class="empty">Образцов пока нет. Загрузите JPG с примером вашего портфолио: агент изучит стиль и будет делать по нему новые работы.</div></div>{% endfor %}
{% if studying %}<script>setTimeout(function(){location.reload()},3000)</script>{% endif %}

{% elif view == 'archive' %}
<div class="tabs">
  <a class="tab {{ 'on' if tab == 'archived' }}" href="{{ url_for('archive_page') }}">В архиве<b>{{ pf.archived }}</b></a>
  {% if user.role == 'manager' %}<a class="tab {{ 'on' if tab == 'soon' }}" href="{{ url_for('archive_page', tab='soon') }}">Скоро в архив<b>{{ soon|length }}</b></a>
  <a class="tab {{ 'on' if tab == 'settings' }}" href="{{ url_for('archive_page', tab='settings') }}">Настройки архива</a>{% endif %}
</div>
<script>function selAll(e){document.querySelectorAll('.cb').forEach(function(c){c.checked=e.checked})}</script>

{% if tab == 'archived' %}
<form method="get" class="row" style="margin-bottom:12px"><input name="q" value="{{ q }}" placeholder="Поиск по названию или клиенту"></form>
<form method="post" action="{{ url_for('archive_bulk') }}"><div class="box wrap">
  {% if rows %}<table><tr><th><input type="checkbox" aria-label="Выбрать все" onclick="selAll(this)"></th><th>№</th><th>Заказ</th><th>Статус</th><th>В архиве с</th><th>Файлы</th><th></th></tr>
  {% for o in rows %}<tr><td><input class="cb" type="checkbox" name="ids" value="{{ o.id }}"></td><td>{{ o.id }}</td>
    <td><a href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a><br><span class="mute">{{ o.client or 'Клиент не указан' }}</span></td>
    <td><span class="st st-{{ o.status }}">{{ o.status }}</span></td>
    <td class="mute">{{ o.archived_at|dt }}<br>{{ 'автоматически' if o.archive_reason == 'auto' else 'вручную' }}</td>
    <td class="mute">{{ o.fn }} · {{ (o.fsize or 0)|human }}</td>
    <td style="white-space:nowrap"><a href="{{ url_for('order', oid=o.id) }}">Открыть</a> <button class="ghost" style="margin-left:8px" formaction="{{ url_for('order_restore', oid=o.id) }}">Восстановить</button>{% if user.role == 'manager' %} <button class="ghost" style="margin-left:8px" formaction="{{ url_for('order_pack', oid=o.id) }}" onclick="return confirm('Сжать все файлы заказа №{{ o.id }} в ZIP? Исходные файлы будут удалены.')" title="Сжать все файлы заказа в ZIP">🗜 Сжать файлы</button>{% endif %}</td></tr>{% endfor %}</table>
  <button name="action" value="restore">Восстановить выбранные</button>
  {% if user.role == 'manager' %}<button name="action" value="pack" class="ghost" onclick="return confirm('Сжать все файлы выбранных заказов в ZIP? Исходные файлы будут удалены.')">🗜 Сжать файлы выбранных</button>{% endif %}
  {% else %}<div class="empty">{{ 'Ничего не найдено.' if q else 'В архиве пока пусто. Заказы попадут сюда автоматически после периода без активности или по кнопке «Отправить в архив».' }}</div>{% endif %}
</div></form>

{% elif tab == 'soon' %}
<form method="post" action="{{ url_for('archive_bulk') }}"><div class="box wrap">
  {% if not st.enabled %}<div class="alert soon">Автоархивация выключена. Заказы можно отправлять в архив вручную.</div>{% endif %}
  {% if soon %}<table><tr><th><input type="checkbox" aria-label="Выбрать все" onclick="selAll(this)"></th><th>№</th><th>Заказ</th><th>Статус</th><th>Последняя активность</th><th>Срок архивации</th><th></th></tr>
  {% for c in soon %}<tr><td><input class="cb" type="checkbox" name="ids" value="{{ c.o.id }}"></td><td>{{ c.o.id }}</td>
    <td><a href="{{ url_for('order', oid=c.o.id) }}"><b>{{ c.o.title }}</b></a><br><span class="mute">{{ c.o.client or 'Клиент не указан' }}</span></td>
    <td><span class="st st-{{ c.o.status }}">{{ c.o.status }}</span></td><td class="mute">{{ c.o.updated_at|dt }}</td>
    <td>{{ c.due.strftime('%d.%m.%Y') }}<span class="due {{ 'late' if c.ready else 'soon' }}">{% if c.state == 'wait' %}ждёт портфолио{% elif c.ready %}готов к архивации{% else %}через {{ c.days_left }} дн.{% endif %}</span></td>
    <td style="white-space:nowrap"><button class="ghost" formaction="{{ url_for('order_archive', oid=c.o.id) }}">В архив</button> <button class="ghost" formaction="{{ url_for('order_keep', oid=c.o.id) }}">Не архивировать</button></td></tr>{% endfor %}</table>
  <button name="action" value="archive">Архивировать выбранные</button>
  {% else %}<div class="empty">В ближайшие {{ SOON_ARCHIVE_DAYS }} дней архивировать нечего.</div>{% endif %}
</div></form>

{% else %}
<div class="grid">
<form class="box" method="post" action="{{ url_for('archive_settings_save') }}"><h2>Автоматическая архивация</h2>
  <label class="chk"><input type="checkbox" name="enabled" {{ 'checked' if st.enabled }}> Включена</label>
  <div class="row"><div><label>Выполненные: через сколько дней без активности</label><input type="number" min="0" max="3650" name="days_done" value="{{ st.days_done }}"></div>
    <div><label>Невыполненные: через сколько дней</label><input type="number" min="0" max="3650" name="days_open" value="{{ st.days_open }}"></div></div>
  <p class="mute">0 = автоматически не архивировать. Активность — это любые изменения заказа: статус, данные, загрузка и удаление файлов.</p>
  <label class="chk"><input type="checkbox" name="wait_portfolio" {{ 'checked' if st.wait_portfolio }}> Не архивировать выполненные заказы, пока не загружено портфолио</label>
  <label>Папка архива</label>
  <div class="row"><input id="aroot" name="root" value="{{ eff_root if st.root else '' }}" placeholder="{{ default_root }}"><button type="button" id="abrowse" style="display:none;margin:0;flex:none">Обзор…</button></div>
  <p class="mute">Пусто = папка «Архив» внутри хранилища. Можно указать другой диск. Уже архивированные заказы остаются там, где лежат.</p>
  <button>Сохранить</button></form>
<div><div class="box"><h2>Проверка</h2>
  <p class="mute">Автоматическая проверка идёт раз в час. {% if last %}Последняя: {{ last[0]|dt }}, отправлено в архив: {{ last[1] }}{% if last[2] != '0' %}, ошибок: {{ last[2] }}{% endif %}.{% else %}Ещё не запускалась.{% endif %}</p>
  <form method="post" action="{{ url_for('archive_run') }}" onsubmit="return confirm('Отправить в архив все заказы, срок которых наступил?')"><button>Архивировать устаревшие сейчас</button></form></div>
  <div class="box wrap"><h2>Журнал</h2>
  {% if log %}<table>{% for r in log %}<tr><td class="mute">{{ r.at|dt }}</td><td>№{{ r.order_id }} {{ r.title }}</td><td>{{ 'В архив' if r.action == 'archive' else 'Восстановлен' }}<span class="mute"> · {{ r.who }}</span></td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Событий пока нет.</div>{% endif %}</div></div>
</div>
<script>var ab=document.getElementById('abrowse');function sh(){if(window.pywebview&&window.pywebview.api)ab.style.display='inline-block'}
window.addEventListener('pywebviewready',sh);sh();
ab.onclick=async function(){var r=await window.pywebview.api.pick_folder();if(r)document.getElementById('aroot').value=r};</script>
{% endif %}

{% elif view == 'backups' %}
<div class="box">
  <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">
    <h2 style="margin:0">Снимки</h2>
    <form method="post" action="{{ url_for('backups_make') }}" style="margin-left:auto"><button>Сделать снимок сейчас</button></form>
    <form method="post" action="{{ url_for('backups_verify') }}"><button class="ghost" style="color:var(--ink)">Проверить снимки</button></form>
  </div>
  <form method="post" action="{{ url_for('backups_cloud') }}" class="row" style="align-items:end;margin-bottom:12px">
    <div style="flex:1"><label>Папка облачной копии (полный путь)</label><input name="path" value="{{ cloud }}" placeholder="D:/Backup/Заказы"></div>
    <button style="margin:0;flex:none">Скопировать последний снимок</button>
  </form>
  {% if items %}<table><tr><th>Файл</th><th>Размер</th><th>Дата</th><th></th></tr>
  {% for it in items %}<tr><td>{{ it.name }}</td><td>{{ it.size }}</td><td>{{ it.mtime }}</td>
    <td><form method="post" action="{{ url_for('backups_restore') }}" style="display:inline"><input type="hidden" name="name" value="{{ it.name }}"><button class="ghost">Восстановить</button></form></td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Снимков пока нет.</div>{% endif %}
</div>

{% elif view == 'audit' %}
<div class="box wrap">
  <h2 style="margin:0 0 8px">Журнал изменений</h2>
  {% if rows %}<table><tr><th>Время</th><th>Пользователь</th><th>Действие</th><th>Объект</th><th>ID</th><th>Было</th><th>Стало</th></tr>
  {% for r in rows %}<tr><td class="mute" style="white-space:nowrap">{{ r['at']|dt }}</td><td>{{ r['username'] }}</td><td>{{ r['action'] }}</td><td>{{ r['entity'] }}</td><td>{{ r['entity_id'] }}</td><td class="mute">{{ r['old_value'] }}</td><td class="mute">{{ r['new_value'] }}</td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Событий пока нет.</div>{% endif %}
</div>

{% elif view == 'templates' %}
<div class="box">
  <h2 style="margin:0 0 8px">Шаблоны заказов</h2>
  <form method="post" action="{{ url_for('template_new') }}">
    <div class="row"><input name="name" placeholder="Имя шаблона" required><input name="title" placeholder="Название заказа" required><input name="deadline_days" type="number" value="0" min="0" placeholder="Срок через (дней)" style="max-width:160px"></div>
    <select name="client_id" style="margin-top:8px"><option value="">— клиент —</option>{% for c in clients %}<option value="{{ c.id }}">{{ c.name }}</option>{% endfor %}</select>
    <textarea name="description" placeholder="Описание" rows="2" style="margin-top:8px"></textarea>
    <button style="margin-top:8px">Сохранить шаблон</button>
  </form>
</div>
<div class="box wrap">
  {% if rows %}<table><tr><th>Имя</th><th>Заказ</th><th>Клиент</th><th>Срок (дн.)</th><th></th></tr>
  {% for t in rows %}<tr><td>{{ t.name }}</td><td>{{ t.title }}</td><td>{{ t.client_name or '—' }}</td><td>{{ t.deadline_days }}</td>
    <td style="white-space:nowrap"><form method="post" action="{{ url_for('template_apply', tid=t.id) }}" style="display:inline"><button class="ghost">Создать заказ</button></form>
      <form method="post" action="{{ url_for('template_delete', tid=t.id) }}" style="display:inline" onsubmit="return confirm('Удалить шаблон?')"><button class="ghost">Удалить</button></form></td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Шаблонов пока нет.</div>{% endif %}
</div>

{% elif view == 'notifications' %}
<div class="box">
  <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">
    <h2 style="margin:0">Уведомления</h2>
    <form method="post" action="{{ url_for('notifications_read_all') }}" style="margin-left:auto"><button class="ghost">Прочитать все</button></form>
  </div>
  <form method="get" class="filters" style="margin-bottom:10px">
    <select name="filter" aria-label="Фильтр"><option value="all" {{ 'selected' if filt=='all' }}>Все</option><option value="unread" {{ 'selected' if filt=='unread' }}>Непрочитанные</option><option value="read" {{ 'selected' if filt=='read' }}>Прочитанные</option></select>
    <select name="kind" aria-label="Тип"><option value="" {{ 'selected' if not kind }}>Все типы</option><option value="task_overdue" {{ 'selected' if kind=='task_overdue' }}>Просроченные задачи</option><option value="order_overdue" {{ 'selected' if kind=='order_overdue' }}>Просроченные заказы</option></select>
    <button>Показать</button>
  </form>
  {% if rows %}<table><tr><th></th><th>Уведомление</th><th>Когда</th><th></th></tr>
  {% for r in rows %}<tr style="{{ 'opacity:.6' if r.read }}">
    <td>{% if r.kind == 'task_overdue' %}⏰{% else %}📅{% endif %}</td>
    <td><a href="{{ r.link or '#' }}"><b>{{ r.title }}</b></a>{% if r.body %}<br><span class="mute" style="font-size:12px">{{ r.body }}</span>{% endif %}</td>
    <td class="mute" style="white-space:nowrap">{{ r.created|dt }}</td>
    <td style="white-space:nowrap">{% if not r.read %}<form method="post" action="{{ url_for('notification_read', nid=r.id) }}" style="display:inline"><button class="ghost">Прочитано</button></form>{% else %}<span class="mute" style="font-size:12px">прочитано</span>{% endif %}</td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Уведомлений нет.</div>{% endif %}
</div>

{% elif view == 'portfolio' %}
<div class="tabs">
  <a class="tab {{ 'on' if tab == 'missing' }}" href="{{ url_for('portfolio_page', tab='missing') }}">Не загружено<b>{{ cnt.missing }}</b></a>
  <a class="tab {{ 'on' if tab == 'done' }}" href="{{ url_for('portfolio_page', tab='done') }}">Загружено<b>{{ cnt.done }}</b></a>
  <a class="tab {{ 'on' if tab == 'all' }}" href="{{ url_for('portfolio_page', tab='all') }}">Все заказы<b>{{ cnt.total }}</b></a>
</div>
<div class="box wrap">
  {% if rows %}<table><tr><th>№</th><th>Заказ</th><th>Клиент</th><th>Статус заказа</th><th>Портфолио</th><th></th></tr>
  {% for o in rows %}<tr><td>{{ o.id }}</td>
    <td><a href="{{ url_for('order', oid=o.id) }}#portfolio"><b>{{ o.title }}</b></a></td><td>{{ o.client or '—' }}</td>
    <td><span class="st st-{{ o.status }}">{{ o.status }}</span></td>
    <td>{% if o.pfn %}<span class="pfc ok">✔ Загружено · файлов: {{ o.pfn }}</span>{% else %}<span class="pfc no">✖ Не загружено</span>{% endif %}</td>
    <td><a href="{{ url_for('order', oid=o.id) }}#portfolio">{{ 'Открыть' if o.pfn else 'Добавить' }}</a></td></tr>{% endfor %}</table>
  {% else %}<div class="empty">{{ 'Во всех заказах портфолио загружено.' if tab == 'missing' else 'Загруженного портфолио пока нет.' if tab == 'done' else 'Заказов пока нет.' }}</div>{% endif %}
</div>

{% elif view == 'update_build' %}
<div class="box"><h2>Сборка обновления</h2>
  <p class="mute" id="st">Идёт сборка. Не закрывайте программу, это может занять несколько минут.</p>
  <pre id="log" style="max-height:380px;overflow:auto;background:var(--bg);border:1px solid var(--line);border-radius:5px;padding:10px;font:12px/1.4 Consolas,monospace;white-space:pre-wrap"></pre>
  <a id="back" href="{{ url_for('update_page') }}" style="display:none">← К обновлению</a></div>
<script>
var log=document.getElementById('log'),st=document.getElementById('st'),back=document.getElementById('back'),down=false,n=0;
function tick(){fetch('{{ url_for("update_build_status") }}').then(function(r){return r.json()}).then(function(j){
 log.textContent=j.log.join(String.fromCharCode(10));log.scrollTop=log.scrollHeight;
 if(j.state==='running'){setTimeout(tick,1500)}
 else if(j.state==='error'){st.textContent='Ошибка: '+j.error;back.style.display='inline'}
 else if(j.state==='done'){st.textContent='Сборка готова. Программа перезапустится сама...';setTimeout(wait,2000)}
 else{st.textContent='Сборка не запущена.';back.style.display='inline'}
}).catch(function(){setTimeout(wait,1500)})}
function wait(){n++;fetch('/login').then(function(){if(down||n>60){location.href='/'}else{setTimeout(wait,1500)}}).catch(function(){down=true;setTimeout(wait,1500)})}
tick();
</script>

{% elif view == 'update' %}
<div class="grid"><div class="box"><h2>Обновление программы</h2>
  <p>Текущая версия: <b>{{ APP_VERSION }}</b> <span class="mute">({{ 'собранный .exe' if mode == 'exe' else 'скрипт app.py' }})</span></p>
  {% if not done %}
    {% if found %}<div class="alert soon">Найден файл обновления: версия <b>{{ found.version }}</b><br><span class="path">{{ found.path }}</span></div>
      <form method="post" action="{{ url_for('update_local') }}" onsubmit="return confirm('Установить найденное обновление? Программа перезапустится.')"><button>{{ 'Собрать и установить' if mode == 'exe' else 'Установить' }}</button></form>
      {% if mode == 'exe' %}<p class="mute">Программа сама соберёт новый exe. Нужен Python 3.8+ (лучше 3.12) на этом компьютере. Сборка занимает несколько минут, интернет нужен, если пакеты ещё не установлены.</p>{% endif %}
    {% else %}<p class="mute">Файл обновления не найден. Положите новый app.py в папку <span class="path">{{ base_dir }}/update</span> и обновите страницу: программа найдёт его сама.</p>{% endif %}
  {% endif %}
  {% if done %}<div class="alert soon">Обновление установлено. Программа перезапустится через пару секунд. Данные и файлы заказов не затронуты.</div>
  {% else %}
    {% if src %}<p class="mute">Источник: {{ src }}</p><form method="post" action="{{ url_for('update_check') }}"><button>Проверить обновления</button></form>
    {% else %}<p class="mute">Источник обновлений не задан: добавьте строку UPDATE_SOURCE=адрес или папка в config.txt. Обновить можно и из файла справа.</p>{% endif %}
    {% if info %}{% if info.newer %}<div class="alert soon" style="margin-top:12px">Доступна версия <b>{{ info.version }}</b>. {{ info.notes }}</div>
      <form method="post" action="{{ url_for('update_install') }}" onsubmit="return confirm('Установить обновление и перезапустить программу?')"><button>Скачать и установить</button></form>
    {% else %}<p style="margin-top:12px">У вас последняя версия ({{ info.version }}).</p>{% endif %}{% endif %}
  {% endif %}</div>
  <form class="box" method="post" action="{{ url_for('update_upload') }}" enctype="multipart/form-data" onsubmit="return confirm('Установить обновление из файла и перезапустить программу?')">
    <h2>Обновить из файла</h2><p class="mute">Выберите файл {{ 'OrdersPanel.exe' if mode == 'exe' else 'app.py' }} новой версии и файл version.json из той же папки обновления: по нему проверяются контрольная сумма и версия. Ставьте обновления только из надёжных источников. Копия текущей версии сохранится в папке backup.</p>
    <label>Файл новой версии — {{ 'OrdersPanel.exe' if mode == 'exe' else 'app.py' }}</label>
    <input type="file" name="file" accept="{{ '.exe' if mode == 'exe' else '.py' }}" required>
    <label>Файл version.json (из той же папки)</label>
    <input type="file" name="meta" accept=".json,application/json" required><button>Установить</button></form></div>

{% elif view == 'clients' %}
<div class="tabs"><a class="tab {{ 'on' if not reg }}" href="{{ url_for('clients') }}">Все клиенты</a><a class="tab {{ 'on' if reg }}" href="{{ url_for('clients', regular=1) }}">★ Постоянные клиенты</a></div>
<div class="grid">
  <div class="box wrap">
    <form method="get" class="row" style="margin-bottom:10px"><input name="q" value="{{ q }}" placeholder="Поиск по имени, телефону, e-mail">{% if reg %}<input type="hidden" name="regular" value="1">{% endif %}</form>
    {% if rows %}<table><tr><th></th><th>Клиент</th><th>Контакты</th><th>Заказов</th></tr>
    {% for r in rows %}<tr><td>{% if r.photo %}<img class="ph sm" src="{{ url_for('client_photo', cid=r.id) }}" alt="">{% endif %}</td>
      <td><a href="{{ url_for('client', cid=r.id) }}"><b>{{ r.name }}</b></a>{% if r.regular %} <span class="st star">★</span>{% endif %}</td>
      <td class="mute">{{ r.phone or '' }}<br>{{ r.email or '' }}{% if r.telegram %}<br>TG: {{ r.telegram }}{% endif %}{% if r.whatsapp %}<br>WA: {{ r.whatsapp }}{% endif %}</td><td>{{ r.n }}</td></tr>{% endfor %}</table>
    {% else %}<div class="empty">{{ 'Постоянных клиентов пока нет. Отметьте клиента в его карточке.' if reg else 'Клиентов пока нет.' }}</div>{% endif %}
  </div>
  <form class="box" method="post" action="{{ url_for('client_add') }}" enctype="multipart/form-data"><h2>Новый клиент</h2>
    <label>Имя / компания</label><input name="name" required><label>Телефон</label><input name="phone">
    <label>E-mail</label><input name="email">
    <label>Telegram (@ник или номер)</label><input name="telegram" placeholder="@username"><label>WhatsApp (номер)</label><input name="whatsapp" placeholder="+90 555 000 00 00"><label>Заметки</label><textarea name="notes" rows="3"></textarea>
    <label>Фото клиента</label><input type="file" name="photo" accept="image/*">
    <label class="chk"><input type="checkbox" name="regular"> Постоянный клиент</label><button>Добавить</button></form>
</div>

{% elif view == 'client' %}
<p><a href="{{ url_for('clients') }}">← Клиенты</a></p>
<div class="grid">
  <div class="box wrap"><h2>Заказы клиента</h2>
    {% if orders %}<table><tr><th>№</th><th>Заказ</th><th>Срок</th><th>Статус</th></tr>
    {% for o in orders %}<tr><td>{{ o.id }}</td><td><a href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a>{% if o.archived %} <span class="st">📦 архив</span>{% endif %}</td><td>{{ o.deadline or '—' }}</td><td><span class="st st-{{ o.status }}">{{ o.status }}</span></td></tr>{% endfor %}</table>
    {% else %}<div class="empty">Заказов пока нет.</div>{% endif %}</div>
  <div>
    <form class="box" method="post" action="{{ url_for('client_edit', cid=c.id) }}" enctype="multipart/form-data"><h2>Клиент №{{ c.id }}</h2>
      {% if c.photo %}<img class="ph" src="{{ url_for('client_photo', cid=c.id) }}" alt=""><label class="chk"><input type="checkbox" name="remove_photo"> Удалить фото</label>{% endif %}
      <label>{{ 'Заменить фото' if c.photo else 'Фото клиента' }}</label><input type="file" name="photo" accept="image/*">
      <label>Имя / компания</label><input name="name" value="{{ c.name }}" required><label>Телефон</label><input name="phone" value="{{ c.phone or '' }}">
      <label>E-mail</label><input name="email" value="{{ c.email or '' }}">
      <label>Telegram (@ник или номер)</label><input name="telegram" value="{{ c.telegram or '' }}"><label>WhatsApp (номер)</label><input name="whatsapp" value="{{ c.whatsapp or '' }}"><label>Заметки</label><textarea name="notes" rows="4">{{ c.notes or '' }}</textarea>
      <label class="chk"><input type="checkbox" name="regular" {{ 'checked' if c.regular }}> ★ Постоянный клиент</label>
      <button>Сохранить</button><p class="mute">Добавлен {{ c.created }}</p></form>
    <div class="box" style="margin-top:16px"><h2>Личный кабинет клиента</h2>
      <p class="mute">Одна постоянная ссылка: все заказы клиента, суммы и остаток.</p>
      {% if portal_url %}<input value="{{ portal_url }}" readonly onclick="this.select()" style="font-size:12px">
      <p class="mute">Скопируйте ссылку и отправьте клиенту.</p>{% endif %}
      <form method="post" action="{{ url_for('client_portal_create', cid=c.id) }}"><button class="ghost" style="color:var(--ink)">{{ 'Показать ссылку' if not portal_url else 'Обновить ссылку' }}</button></form></div>
    <form method="post" action="{{ url_for('client_delete', cid=c.id) }}" onsubmit="return confirm('Удалить клиента?')"><button class="ghost">Удалить клиента</button></form>
  </div>
</div>

{% elif view == 'index' %}
{% if upd %}<div class="alert soon">Найдено обновление программы: версия <b>{{ upd.version }}</b>. <a href="{{ url_for('update_page') }}">Установить</a></div>{% endif %}
{% if arch and arch.n %}<div class="alert soon">Скоро в архив: заказов — <b>{{ arch.n }}</b>. <a href="{{ url_for('archive_page', tab='soon') }}">Посмотреть</a></div>{% endif %}
{% if alerts %}<details class="alerts">
  <summary>Сроки: <b>{{ alerts|length }}</b>{% if late_n %} · <span class="late-t">просрочено {{ late_n }}</span>{% endif %}{% if alerts|length > late_n %} · скоро {{ alerts|length - late_n }}{% endif %}</summary>
  {% for o, d in alerts %}<div class="alert {{ d[0] }}"><a href="{{ url_for('order', oid=o.id) }}">№{{ o.id }} {{ o.title }}</a> — {{ d[1] }}</div>{% endfor %}
</details>{% endif %}
<div class="tabs">
  <a class="tab {{ 'on' if not status }}" href="{{ index_url(status='') }}">Все<b>{{ total }}</b></a>
  {% for s in statuses %}<a class="tab {{ 'on' if status == s }}" href="{{ index_url(status=s) }}">{{ s }}<b>{{ counts.get(s, 0) }}</b></a>{% endfor %}
  {% if user.role == 'manager' %}<button type="button" class="newbtn" onclick="document.getElementById('newdlg').showModal()">+ Новый заказ</button>{% endif %}
</div>
<div class="grid one">
  <div class="box ovbox">
    <form method="get" class="filters">
      {% if status %}<input type="hidden" name="status" value="{{ status }}">{% endif %}
      <input type="search" name="q" value="{{ q }}" placeholder="Поиск: №, название, описание, клиент, телефон">
      {% if user.role == 'manager' %}<select name="exec" aria-label="Исполнитель"><option value="">Все исполнители</option>
        <option value="none" {{ 'selected' if ex == 'none' }}>Без исполнителя</option>
        {% for e in execs %}<option value="{{ e.id }}" {{ 'selected' if ex == e.id|string }}>{{ e.full_name }}</option>{% endfor %}</select>
      <select name="due" aria-label="Срок"><option value="">Любой срок</option>
        <option value="late" {{ 'selected' if due == 'late' }}>Просроченные</option>
        <option value="soon" {{ 'selected' if due == 'soon' }}>Срок ≤ {{ SOON_DAYS }} дн.</option>
        <option value="week" {{ 'selected' if due == 'week' }}>Срок до 7 дней</option>
        <option value="none" {{ 'selected' if due == 'none' }}>Без срока</option></select>{% endif %}
      {% if user.role == 'manager' %}<select name="client" aria-label="Клиент"><option value="">Все клиенты</option>
        {% for c in cls %}<option value="{{ c.id }}" {{ 'selected' if client == c.id|string }}>{{ c.name }}</option>{% endfor %}</select>
      <select name="has" aria-label="Файлы"><option value="">Любые файлы</option>
        <option value="none" {{ 'selected' if hasf == 'none' }}>Без файлов</option>
        <option value="any" {{ 'selected' if hasf == 'any' }}>С файлами</option>
        <option value="material" {{ 'selected' if hasf == 'material' }}>Есть материалы</option>
        <option value="result" {{ 'selected' if hasf == 'result' }}>Есть результаты</option>
        <option value="portfolio" {{ 'selected' if hasf == 'portfolio' }}>Есть портфолио</option>
        <option value="source" {{ 'selected' if hasf == 'source' }}>Есть исходники</option></select>{% endif %}
      <select name="sort" aria-label="Сортировка"><option value="new" {{ 'selected' if sort == 'new' }}>Новые сверху</option>
        <option value="old" {{ 'selected' if sort == 'old' }}>Старые сверху</option>
        <option value="deadline" {{ 'selected' if sort == 'deadline' }}>По сроку</option>
        <option value="status" {{ 'selected' if sort == 'status' }}>По статусу</option></select>
      <label class="chk grp"><input type="checkbox" name="group" value="1" {{ 'checked' if group }}> По клиенту</label>
      <button>Найти</button>
      {% if q or ex or due or client or hasf or sort != 'new' or group %}<a href="{{ url_for('index', status=status or None) }}">Сбросить</a>{% endif %}
    </form>
    {% if q or ex or due or client or hasf %}<p class="mute">Найдено: {{ orders|length }} из {{ total }}</p>{% endif %}
    {% if orders and user.role == 'manager' %}<form id="bulkorders" method="post" action="{{ url_for('orders_bulk') }}" class="bulkbar2">
      <b>Выбранные:</b>
      <select name="status" aria-label="Новый статус"><option value="">Статус…</option>{% for s in statuses %}<option>{{ s }}</option>{% endfor %}</select>
      <button name="action" value="status">Применить статус</button>
      <select name="assignee" aria-label="Исполнитель"><option value="">Исполнитель…</option>{% for e in execs %}<option value="{{ e.id }}">{{ e.full_name }}</option>{% endfor %}</select>
      <button name="action" value="assign">Назначить</button>
      <button name="action" value="archive" class="ghost" style="color:var(--warn)" onclick="return confirm('Отправить выбранные заказы в архив?')">В архив</button>
    </form>{% endif %}
    {% if orders %}<table><tr>{% if user.role == 'manager' %}<th><input type="checkbox" aria-label="Выбрать все" onclick="document.querySelectorAll('.osel').forEach(function(c){c.checked=this.checked},this)"></th>{% endif %}<th>№</th><th>Заказ</th><th>Исполнитель</th><th>Срок</th><th>Статус</th><th>Файлы<br><span class="mute">мат./гот./исх.</span></th><th>Задачи</th><th>Портфолио</th></tr>
    {% set ns = namespace(prev=None) %}
    {% for o in orders %}{% set _cname = (cmap.get(o.client_id).name if cmap.get(o.client_id) else (o.client or 'Клиент не указан')) %}{% if group and _cname != ns.prev %}<tr class="client-group"><td colspan="9"><b>{{ _cname }}</b> <span class="mute">· {{ client_counts.get(_cname.lower(), 0) }} заказ(ов)</span></td></tr>{% set ns.prev = _cname %}{% endif %}{% set d = due_info(o) %}<tr data-href="{{ url_for('order', oid=o.id) }}">
      {% if user.role == 'manager' %}<td><input type="checkbox" class="osel" form="bulkorders" name="ids" value="{{ o.id }}" aria-label="Выбрать заказ №{{ o.id }}" onclick="event.stopPropagation()"></td>{% endif %}
      <td>{{ o.id }}</td>
      <td><div class="who">{{ avatar(cmap.get(o.client_id)) }}<div><a href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a><br><span class="mute">{{ '★ ' if regs.get(o.client_id) }}{% if cmap.get(o.client_id) and not o.archived %}<a href="{{ url_for('client', cid=o.client_id) }}" title="Карточка клиента">{{ o.client }}</a>{% if cmap[o.client_id].phone %} · {{ cmap[o.client_id].phone }}{% endif %}{% else %}{{ o.client or 'Клиент не указан' }}{% endif %}</span></div></div></td>
      <td>{{ names.get(o.assignee_id) or '—' }}</td>
      <td>{{ o.deadline or '—' }}{% if d %}<span class="due {{ d[0] }}">{{ d[1] }}</span>{% endif %}</td>
      <td><span class="st st-{{ o.status }}">{{ o.status }}</span>
        {% if user.role != 'viewer' and (user.role == 'manager' or o.status != 'Выполнен') %}<form class="stform" method="post" action="{{ url_for('set_status', oid=o.id) }}">
          <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
          <select name="status" aria-label="Сменить статус заказа №{{ o.id }}" onchange="this.form.submit()">
            {% if o.status not in my_statuses %}<option value="" selected disabled>—</option>{% endif %}
            {% for s in my_statuses %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}</select>
          <noscript><button title="Применить">✓</button></noscript></form>{% endif %}</td>
      {% set mat, res, port, src = nfiles.get(o.id) or (0, 0, 0, 0) %}<td class="nf">
        {% if mat %}<a href="{{ url_for('order', oid=o.id) }}#sec-material" title="Материалы заказа">{{ mat }} мат.</a>{% endif %}
        {% if res %}<a href="{{ url_for('order', oid=o.id) }}#sec-result" title="Выполненные работы">{{ res }} гот.</a>{% endif %}
        {% if src %}<a href="{{ url_for('order', oid=o.id) }}#sec-source" title="Исходники для портфолио">{{ src }} исх.</a>{% endif %}
        {% if not (mat or res or src) %}<span class="mute">—</span>{% endif %}</td>
      {% set tc = tcounts.get(o.id) %}<td>{% if tc %}<a href="{{ url_for('order', oid=o.id) }}#sec-tasks" title="Задачи заказа">{{ tc[0] }}/{{ tc[1] }}</a>{% else %}<span class="mute">—</span>{% endif %}</td>
      <td>{% if port %}<a class="pfc ok" href="{{ url_for('order', oid=o.id) }}#portfolio" title="Портфолио заказа">✔ {{ port }}</a>{% elif o.status == 'Выполнен' %}<a class="pfc no" href="{{ url_for('order', oid=o.id) }}#portfolio" title="Заказ выполнен, портфолио не загружено">✖ нет</a>{% else %}<a class="mute" href="{{ url_for('order', oid=o.id) }}#portfolio" title="Портфолио не загружено">—</a>{% endif %}</td></tr>{% endfor %}</table>
    {% else %}<div class="empty">{{ 'Заказов нет. Создайте первый кнопкой «+ Новый заказ».' if user.role == 'manager' else 'Вам пока не назначены заказы.' }}</div>{% endif %}
  </div>
</div>
{% if user.role == 'manager' %}
<dialog id="newdlg" class="dlg">
  <form method="post" action="{{ url_for('new') }}" enctype="multipart/form-data">
    <div class="dlg-h"><h2>Новый заказ</h2><button type="button" class="dlg-x" onclick="this.closest('dialog').close()" aria-label="Закрыть">✕</button></div>
    <label>Название</label><input name="title" required><label>Клиент</label><select name="client_id"><option value="">— не выбран / новый —</option>{% for c in cls %}<option value="{{ c.id }}">{{ '★ ' if c.regular }}{{ c.name }}</option>{% endfor %}</select>
    <label>Или новый клиент</label><input name="new_client" placeholder="Имя / компания"><input name="new_phone" placeholder="Телефон" style="margin-top:6px">
    <label>Фото нового клиента</label><input type="file" name="new_photo" accept="image/*">
    <label class="chk"><input type="checkbox" name="new_regular"> Постоянный клиент</label>
    <label>Исполнитель</label><select name="assignee"><option value="">Не назначен</option>{% for e in execs %}<option value="{{ e.id }}">{{ e.full_name }}</option>{% endfor %}</select>
    <label>Источник заказа</label><select name="source"><option value="">Не указан</option>{% for s in ORDER_SOURCES %}<option>{{ s }}</option>{% endfor %}</select>
    <label>Срок сдачи</label><input type="date" name="deadline">
    <label>Описание и требования</label><textarea name="description" rows="4"></textarea>
    <label>Прикрепить файлы (ТЗ, образцы)</label><input type="file" name="files" multiple>
    <button>Создать заказ</button></form>
</dialog>
{% endif %}

{% elif view == 'tasks' %}
<div class="box">
  <h2>Мои задачи <span class="mute">· всего {{ tasks|length }}, открыто {{ open_n }}</span></h2>
  <form method="get" class="filters">
    <select name="status" aria-label="Статус"><option value="">Все статусы</option>
      {% for s in TASK_STATUSES %}<option value="{{ s }}" {{ 'selected' if status == s }}>{{ s }}</option>{% endfor %}</select>
    <select name="due" aria-label="Срок"><option value="">Любой срок</option>
      <option value="late" {{ 'selected' if due == 'late' }}>Просроченные</option>
      <option value="soon" {{ 'selected' if due == 'soon' }}>Срок ≤ {{ SOON_DAYS }} дн.</option>
      <option value="week" {{ 'selected' if due == 'week' }}>Срок до 7 дней</option>
      <option value="none" {{ 'selected' if due == 'none' }}>Без срока</option></select>
    {% if user.role == 'manager' %}<select name="assignee" aria-label="Исполнитель"><option value="">Все исполнители</option>
      <option value="none" {{ 'selected' if assignee == 'none' }}>Без исполнителя</option>
      {% for u in users %}<option value="{{ u.id }}" {{ 'selected' if assignee == u.id|string }}>{{ u.full_name }}</option>{% endfor %}</select>{% endif %}
    <input type="search" name="q" value="{{ q }}" placeholder="Поиск: задача, описание, заказ">
    <button>Найти</button>
    {% if status or due or q or assignee %}<a href="{{ url_for('tasks_page') }}">Сбросить</a>{% endif %}
  </form>
  {% if tasks %}<table><tr><th>Задача</th><th>Заказ</th><th>Исполнитель</th><th>Срок</th><th>Приор.</th><th>Время</th><th>Статус</th><th></th></tr>
  {% for t in tasks %}<tr>
    <td><b>{{ t.title }}</b>{% if t.description %}<br><span class="mute" style="font-size:12px">{{ t.description }}</span>{% endif %}</td>
    <td><a href="{{ url_for('order', oid=t.order_id) }}">№{{ t.order_id }} {{ t.order_title }}</a></td>
    <td>{{ t.assignee_name or '—' }}</td>
    <td>{{ t.due or '—' }}</td>
    <td>{{ t.priority or 0 }}</td>
    <td style="white-space:nowrap">
      <span class="tasktimer" data-seconds="{{ t.timer_seconds or 0 }}" data-started="{{ t.timer_started or '' }}" style="font-variant-numeric:tabular-nums">{{ (t.timer_seconds or 0)|fmt_time }}</span>
      <form method="post" action="{{ url_for('task_timer_stop' if t.timer_started else 'task_timer_start', tid=t.id) }}" style="display:inline;margin:0">
        <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
        <button type="submit" class="ib" title="{{ 'Остановить' if t.timer_started else 'Запустить' }}">{{ '⏸' if t.timer_started else '▶' }}</button>
      </form>
    </td>
    <td><form class="stform" method="post" action="{{ url_for('task_status', tid=t.id) }}">
      <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
      <select name="status" aria-label="Статус задачи" onchange="this.form.submit()">
        {% for s in TASK_STATUSES %}<option {{ 'selected' if s == t.status }}>{{ s }}</option>{% endfor %}</select>
      <noscript><button>✓</button></noscript></form></td>
    <td style="white-space:nowrap">
      {% if user.role == 'manager' or t.created_by == user.id or t.assignee_id == user.id %}
      <button type="button" class="ib" onclick="document.getElementById('edittask{{ t.id }}').showModal()" title="Редактировать">✎</button>
      {% endif %}
      {% if user.role == 'manager' or t.created_by == user.id %}
      <form method="post" action="{{ url_for('task_delete', tid=t.id) }}" style="display:inline" onsubmit="return confirm('Удалить задачу?')"><input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}"><button class="ib ghost" title="Удалить">✕</button></form>
      {% endif %}
    </td>
  </tr>
  {% if user.role == 'manager' or t.created_by == user.id or t.assignee_id == user.id %}
  <dialog id="edittask{{ t.id }}" class="dlg">
    <form method="post" action="{{ url_for('task_edit', tid=t.id) }}">
      <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
      <div class="dlg-h"><h2>Задача №{{ t.id }}</h2><button type="button" class="dlg-x" onclick="this.closest('dialog').close()" aria-label="Закрыть">✕</button></div>
      <label>Название</label><input name="title" value="{{ t.title }}" required>
      <label>Описание</label><textarea name="description" rows="3">{{ t.description or '' }}</textarea>
      <label>Исполнитель</label><select name="assignee"><option value="">— не назначен —</option>{% for u in users %}<option value="{{ u.id }}" {{ 'selected' if u.id == t.assignee_id }}>{{ u.full_name }}</option>{% endfor %}</select>
      <label>Срок</label><input type="date" name="due" value="{{ t.due or '' }}">
      <label>Приоритет (0-5)</label><input type="number" name="priority" min="0" max="5" value="{{ t.priority or 0 }}">
      <button>Сохранить</button>
    </form>
  </dialog>
  {% endif %}
  {% endfor %}</table>
  {% else %}<div class="empty">Задач нет.</div>{% endif %}
</div>

{% else %}
{% set d = due_info(o) %}{% set mgr = user.role == 'manager' %}
<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:8px">
  <p style="margin:0"><a href="{{ url_for('index') }}">← Все заказы</a></p>
  <div class="taskwrap" id="taskwrap">
    <button type="button" class="taskbtn" id="taskbtn" aria-expanded="false" aria-controls="sec-tasks" title="Задачи заказа">📋 Задачи <span class="badge">{{ tasks|selectattr('status','ne','Выполнена')|selectattr('status','ne','Отменена')|list|length }}/{{ tasks|length }}</span></button>
    <div class="taskpop" id="taskpop" role="dialog" aria-label="Задачи заказа">
      <div style="display:flex;align-items:center;gap:6px;margin-bottom:6px">
        <b style="flex:1">Задачи заказа</b>
        <button type="button" class="taskpin" id="taskpin" title="Закрепить окно">📌</button>
        <button type="button" class="tclose" id="taskclose" title="Закрыть">✕</button>
      </div>
      <form method="post" action="{{ url_for('task_add', oid=o.id) }}" style="display:flex;gap:4px;margin:6px 0">
        <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
        <input name="title" placeholder="Новая задача..." required style="flex:1;min-width:0">
        <button type="submit" title="Добавить">+</button>
      </form>
      <div style="max-height:60vh;overflow:auto">
      {% for t in tasks %}
      <div style="padding:6px 0;border-bottom:1px solid var(--line)" data-due="{{ t.due or '' }}" data-status="{{ t.status }}">
        <div style="display:flex;align-items:center;gap:4px;font-size:13px">
          <form method="post" action="{{ url_for('task_status', tid=t.id) }}" style="display:inline;margin:0">
            <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
            <input type="hidden" name="status" value="{{ 'Выполнена' if t.status != 'Выполнена' else 'Новая' }}">
            <button type="submit" title="Отметить" style="padding:0 4px">{{ '☑' if t.status == 'Выполнена' else '☐' }}</button>
          </form>
          <span style="flex:1;min-width:0;{{ 'text-decoration:line-through;opacity:.6' if t.status == 'Выполнена' }}">{{ t.title }}</span>
          <span class="tasktimer" data-seconds="{{ t.timer_seconds or 0 }}" data-started="{{ t.timer_started or '' }}" style="font-size:12px;font-variant-numeric:tabular-nums;min-width:62px;text-align:right">{{ (t.timer_seconds or 0)|fmt_time }}</span>
          <form method="post" action="{{ url_for('task_timer_stop' if t.timer_started else 'task_timer_start', tid=t.id) }}" style="display:inline;margin:0">
            <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
            <button type="submit" title="{{ 'Остановить таймер' if t.timer_started else 'Запустить таймер' }}" style="padding:0 4px">{{ '⏸' if t.timer_started else '▶' }}</button>
          </form>
          <form method="post" action="{{ url_for('task_timer_reset', tid=t.id) }}" style="display:inline;margin:0" onsubmit="return confirm('Сбросить таймер?')">
            <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
            <button type="submit" title="Сбросить таймер" style="padding:0 4px">↺</button>
          </form>
          <form method="post" action="{{ url_for('task_delete', tid=t.id) }}" style="display:inline;margin:0" onsubmit="return confirm('Удалить задачу?')">
            <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
            <button type="submit" title="Удалить" style="padding:0 4px">✕</button>
          </form>
        </div>
        {% set tfiles = task_files_map.get(t.id, []) %}
        {% if tfiles %}
        <div style="margin:6px 0 4px 22px;font-size:12px;display:flex;flex-wrap:wrap;gap:6px">
          {% for f in tfiles %}{% set fm = fmeta(f.name) %}
          <div style="display:flex;flex-direction:column;align-items:center;gap:3px;padding:4px;border:1px solid var(--line);border-radius:6px;width:150px">
            <a href="{{ url_for('download', fid=f.id) }}" data-open-viewer title="{{ f.name }}" style="display:flex;align-items:center;justify-content:center;width:142px;height:100px;overflow:hidden">
              {% if fm.thumb %}<img loading="lazy" src="{{ url_for('file_view' if fm.kind == 'svg' else 'file_thumb', fid=f.id) }}" alt="" style="max-width:142px;max-height:100px;object-fit:contain">{% else %}<span class="fico fi-{{ fm.cls }}"><b>{{ fm.label }}</b></span>{% endif %}
            </a>
            <span style="font-size:11px;word-break:break-all;text-align:center;line-height:1.2">{{ f.name }}</span>
            <form method="post" action="{{ url_for('task_detach', tid=t.id) }}" style="display:inline;margin:0">
              <input type="hidden" name="file_id" value="{{ f.id }}">
              <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
              <button type="submit" title="Открепить" style="padding:0 4px;font-size:11px">✕ открепить</button>
            </form>
          </div>
          {% endfor %}
        </div>
        {% endif %}
        <details style="margin:6px 0 2px 22px;font-size:12px">
          <summary style="cursor:pointer;color:var(--mute)">📎 прикрепить файл из материалов</summary>
          <div style="display:flex;flex-wrap:wrap;gap:6px;margin:6px 0">
            {% for m in materials %}{% set mm = fmeta(m.name) %}
            <label style="display:flex;flex-direction:column;align-items:center;gap:3px;padding:4px;border:1px solid var(--line);border-radius:6px;width:140px;cursor:pointer">
              <input type="checkbox" name="file_ids" value="{{ m.id }}" form="attach-{{ t.id }}">
              <span style="display:flex;align-items:center;justify-content:center;width:132px;height:96px;overflow:hidden">
                {% if mm.thumb %}<img loading="lazy" src="{{ url_for('file_view' if mm.kind == 'svg' else 'file_thumb', fid=m.id) }}" alt="" style="max-width:132px;max-height:96px;object-fit:contain">{% else %}<span class="fico fi-{{ mm.cls }}"><b>{{ mm.label }}</b></span>{% endif %}
              </span>
              <span style="font-size:11px;word-break:break-all;text-align:center;line-height:1.2">{{ m.name }}</span>
            </label>
            {% endfor %}
          </div>
          <form id="attach-{{ t.id }}" method="post" action="{{ url_for('task_attach', tid=t.id) }}" style="margin:4px 0">
            <input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}">
            {% if materials %}<button type="submit" style="padding:2px 6px;font-size:12px">Прикрепить выбранные</button>{% else %}<span class="mute">Нет материалов</span>{% endif %}
          </form>
        </details>
      </div>
      {% endfor %}
      {% if not tasks %}<span class="mute" style="font-size:12px">Задач нет</span>{% endif %}
      </div>
    </div>
  </div>
</div>
<script>
document.addEventListener('DOMContentLoaded',function(){var b=document.getElementById('taskbtn'),x=document.getElementById('sec-tasks');if(!b||!x)return;
function set(o){x.classList.toggle('collapsed',!o);b.setAttribute('aria-expanded',o);if(o)try{x.scrollIntoView({behavior:'smooth',block:'start'})}catch(e){}}
b.addEventListener('click',function(e){e.stopPropagation();set(x.classList.contains('collapsed'));});
if(location.hash==='#sec-tasks')set(true);});
document.addEventListener('DOMContentLoaded',function(){var KEY='collapse:';
function apply(el,collapsed){el.classList.toggle('collapsed',collapsed);var btn=el.querySelector('.collapse-btn');if(btn){btn.setAttribute('aria-expanded',collapsed?'false':'true');btn.textContent=collapsed?'▸':'▾';}}
function load(el){if(!el.id)return;var saved=null;try{saved=localStorage.getItem(KEY+el.id)}catch(e){}var collapsed=saved==='1';if(location.hash==='#'+el.id)collapsed=false;apply(el,collapsed);}
document.querySelectorAll('.fsec.collapsible,.collapsible').forEach(function(el){if(!el.querySelector('.collapse-btn'))return;load(el);var btn=el.querySelector('.collapse-btn');btn.addEventListener('click',function(e){e.stopPropagation();var collapsed=!el.classList.contains('collapsed');apply(el,collapsed);try{localStorage.setItem(KEY+el.id,collapsed?'1':'0')}catch(e){}});});
window.addEventListener('hashchange',function(){var id=location.hash.replace('#','');var el=document.getElementById(id);if(el&&(el.classList.contains('fsec')||el.classList.contains('collapsible'))&&el.querySelector('.collapse-btn')){apply(el,false);try{localStorage.setItem(KEY+id,'0')}catch(e){}}});});
(function(){var w=document.getElementById('taskwrap'),pin=document.getElementById('taskpin'),cls=document.getElementById('taskclose');if(!w)return;
if(pin)pin.addEventListener('click',function(e){e.stopPropagation();w.classList.toggle('pinned');pin.classList.toggle('on',w.classList.contains('pinned'));});
if(cls)cls.addEventListener('click',function(e){e.stopPropagation();w.classList.remove('pinned');if(pin)pin.classList.remove('on');w.classList.add('closed');});
w.addEventListener('mouseenter',function(){w.classList.remove('closed');});
})();
(function(){function fmt(s){s=Math.max(0,Math.floor(s));var h=Math.floor(s/3600),m=Math.floor((s%3600)/60),ss=s%60;return (h<10?'0':'')+h+':'+(m<10?'0':'')+m+':'+(ss<10?'0':'')+ss;}
function tick(){document.querySelectorAll('.tasktimer').forEach(function(el){var sec=parseInt(el.dataset.seconds||'0',10)||0,start=el.dataset.started||'';if(start){var t=new Date(start.replace(' ','T'));if(!isNaN(t)){var now=new Date();var cur=sec+Math.floor((now-t)/1000);el.textContent=fmt(cur);}}else{el.textContent=fmt(sec);}});}
tick();setInterval(tick,1000);})();
(function(){var now=new Date();now.setHours(0,0,0,0);var hasOverdue=false;document.querySelectorAll('[data-due]').forEach(function(el){var due=el.dataset.due;if(!due)return;var st=el.dataset.status||'';if(st==='Выполнена'||st==='Отменена')return;var d=new Date(due);if(!isNaN(d)&&d<now)hasOverdue=true;});if(hasOverdue&&window.speechSynthesis){var u=new SpeechSynthesisUtterance('Антон, пора работать');u.lang='ru-RU';window.speechSynthesis.speak(u);}})();
</script>
{% if d %}<div class="alert {{ d[0] }}">{{ d[1]|capitalize }}</div>{% endif %}
{% if not portfolio and not o.archived %}<div class="alert soon">Портфолио к этому заказу не добавлено. <a href="#portfolio">Добавить</a></div>{% endif %}
<div class="grid">
  <div>
    {% macro files(list, kind, title, hint, may_upload, may_delete, mode='list') %}
    {% set ns = namespace(t=0) %}{% for f in list %}{% set ns.t = ns.t + (f.size or 0) %}{% endfor %}
    <div class="box fsec collapsible" id="sec-{{ kind }}" data-kind="{{ kind }}" data-mode="{{ mode }}">
      <div class="fhead"><button type="button" class="collapse-btn" aria-expanded="true" aria-controls="sec-{{ kind }}" title="Свернуть/развернуть">▾</button><h2>{{ title }}</h2><span class="mute">Файлов: {{ list|length }} · {{ ns.t|human }}</span>
        <div class="ftools">
          {% if list|length > 1 %}<input class="fsearch" type="search" placeholder="Поиск" aria-label="Поиск по файлам">
          <select class="fsort" aria-label="Сортировка"><option value="new">Новые сверху</option><option value="old">Старые сверху</option><option value="name">По имени</option><option value="size">По размеру</option></select>{% endif %}
          <span class="fmode"><button type="button" data-m="list" title="Список" aria-label="Список">☰</button><button type="button" data-m="cards" title="Карточки" aria-label="Карточки">▦</button></span>
          {% if list %}<a class="tl" href="{{ url_for('section_zip', oid=o.id, kind=kind) }}" title="Скачать все файлы раздела одним архивом">⬇ ZIP</a>{% endif %}
          {% if list and o.archived and user.role == 'manager' %}<form method="post" action="{{ url_for('section_pack', oid=o.id, kind=kind) }}" style="display:inline" onsubmit="return confirm('Сжать все файлы раздела в один ZIP в этой же папке? Исходные файлы будут удалены.')"><button class="tl" title="Сжать все файлы раздела в один ZIP в этой же папке и удалить исходники">🗜 Сжать всё</button></form>{% endif %}
          {% if local %}<form method="post" action="{{ url_for('section_folder', oid=o.id, kind=kind) }}" style="display:inline"><button class="tl" title="Открыть папку раздела на компьютере">📂 Папка</button></form>{% endif %}
        </div></div>
      <div class="sec-body">
      {% if list %}
      <form class="bulkbar" id="bulk-{{ kind }}" method="post" action="{{ url_for('files_bulk', oid=o.id) }}" hidden>
        <label class="chk"><input type="checkbox" class="fall"> Все</label><b class="bcount"></b>
        {% if not o.archived %}<select name="target" aria-label="Раздел назначения">{% for k, lbl in targets %}{% if k != kind %}<option value="{{ k }}">{{ lbl }}</option>{% endif %}{% endfor %}</select>
        <button name="action" value="copy">Копировать в…</button>
        {% if may_delete %}<button name="action" value="move">Переместить в…</button>{% endif %}{% endif %}
        <button name="action" value="zip" class="plain">⬇ ZIP</button>
        {% if user.role == 'manager' %}{% if o.archived %}<button name="action" value="pack" class="plain" onclick="return confirm('Сжать выбранные файлы в один ZIP в этой же папке? Исходные файлы будут удалены.')" title="Все выбранные файлы в один ZIP, исходники удаляются">🗜 В один ZIP</button>
        <button name="action" value="pack_each" class="plain" onclick="return confirm('Сжать каждый выбранный файл в отдельный ZIP? Исходные файлы будут удалены.')" title="Каждый файл в свой ZIP, исходники удаляются">🗜 Каждый в свой ZIP</button>{% endif %}
        <button name="action" value="unpack" class="plain" onclick="return confirm('Распаковать выбранные ZIP-файлы в эту же папку? Сами архивы будут удалены.')" title="Распаковать выбранные ZIP-файлы">📦 Распаковать</button>{% endif %}
        {% if may_delete and not o.archived %}<button name="action" value="delete" class="ghost" onclick="return confirm('Удалить выбранные файлы?')">Удалить</button>{% endif %}
      </form>
      <div class="fgrid">
        {% for f in list %}{% set m = fmeta(f.name) %}
        <div class="fitem" data-id="{{ f.id }}" data-name="{{ f.name|lower }}" data-size="{{ f.size or 0 }}" data-kind="{{ m.kind }}" data-title="{{ f.name }}"
             data-view="{{ url_for('file_view', fid=f.id) }}" data-dl="{{ url_for('download', fid=f.id) }}" data-text="{{ url_for('file_text_view', fid=f.id) }}"
             data-big="{{ url_for('file_thumb', fid=f.id, s='big') }}" data-open="{{ url_for('file_open', fid=f.id) }}">
          <input type="checkbox" class="fsel" form="bulk-{{ kind }}" name="ids" value="{{ f.id }}" aria-label="Выбрать {{ f.name }}">
          <a class="fthumb" href="{{ url_for('download', fid=f.id) }}" data-open-viewer title="Открыть">
            {% if m.thumb %}<img loading="lazy" src="{{ url_for('file_view' if m.kind == 'svg' else 'file_thumb', fid=f.id) }}" alt="" onerror="this.hidden=true;this.nextElementSibling.hidden=false">{% endif %}<span class="fico fi-{{ m.cls }}" {{ 'hidden' if m.thumb }}><b>{{ m.label }}</b></span></a>
          <div class="fmeta"><a class="fname" href="{{ url_for('download', fid=f.id) }}" data-open-viewer title="{{ f.name }}">{{ f.name }}</a><span class="mute">{{ f.size|human }} · {{ f.uploaded }}</span></div>
          <div class="fact">
            <button type="button" class="ib" data-open-viewer title="Открыть" aria-label="Открыть">👁</button>
            <a class="ib" href="{{ url_for('download', fid=f.id) }}" title="Скачать" aria-label="Скачать">⬇</a>
            <details class="fmenu"><summary class="ib" title="Ещё" aria-label="Ещё действия">⋯</summary><div class="fmenu-list">
              {% if local %}<form method="post" action="{{ url_for('file_open', fid=f.id) }}"><button>🖥 Открыть на компьютере</button></form>
              <form method="post" action="{{ url_for('file_open', fid=f.id, mode='reveal') }}"><button>📂 Показать в папке</button></form>
              <button type="button" data-path="{{ fpath(o, f) }}" onclick="copyPath(this)">📋 Копировать путь</button>{% endif %}
              {% if user.role == 'manager' %}{% if f.name.lower().endswith('.zip') %}<form method="post" action="{{ url_for('files_bulk', oid=o.id) }}" onsubmit="return confirm('Распаковать архив в эту же папку? Сам архив будет удалён.')"><input type="hidden" name="ids" value="{{ f.id }}"><input type="hidden" name="action" value="unpack"><button>📦 Распаковать</button></form>
              {% elif o.archived %}<form method="post" action="{{ url_for('files_bulk', oid=o.id) }}" onsubmit="return confirm('Сжать файл в ZIP в этой же папке? Исходный файл будет удалён.')"><input type="hidden" name="ids" value="{{ f.id }}"><input type="hidden" name="action" value="pack_each"><button>🗜 Сжать в ZIP</button></form>{% endif %}{% endif %}
              {% if kind != 'source' and 'source' in target_kinds %}<form method="post" action="{{ url_for('files_bulk', oid=o.id) }}"><input type="hidden" name="ids" value="{{ f.id }}"><input type="hidden" name="action" value="copy"><input type="hidden" name="target" value="source"><button>➕ В исходники портфолио</button></form>{% endif %}
              <form method="get" action="{{ url_for('preflight_page', fid=f.id) }}"><button>🔍 Техконтроль макета</button></form>
              {% if user.role == 'manager' %}<form method="get" action="{{ url_for('compare_versions', fid=f.id) }}"><button>🆚 Сравнить версии</button></form>{% endif %}
              {% if may_delete and not o.archived %}<form method="post" action="{{ url_for('file_rename', fid=f.id) }}"><input type="hidden" name="name"><button type="button" data-name="{{ f.name }}" onclick="renameFile(this)">✎ Переименовать</button></form>
              <form method="post" action="{{ url_for('delete_file', fid=f.id) }}" onsubmit="return confirm('Удалить файл?')"><button class="danger">🗑 Удалить</button></form>{% endif %}
            </div></details>
          </div>
        </div>{% endfor %}
      </div>
      {% else %}<div class="empty">{{ hint }}</div>{% endif %}
      {% if may_upload and not o.archived %}<form class="dropform" method="post" action="{{ url_for('upload', oid=o.id, kind=kind) }}" enctype="multipart/form-data">
        <div class="drop"><span>⬆ Перетащите файлы в этот раздел или выберите:</span><input type="file" name="files" multiple><button>Загрузить</button>
          <div class="prog" hidden><i></i><span></span></div></div></form>{% endif %}
      </div>
    </div>{% endmacro %}
    {{ files(materials, 'material', 'Материалы заказа', 'Вложений пока нет.', mgr, mgr) }}
    {{ files(results, 'result', 'Выполненные работы', 'Готовых работ пока нет. После загрузки статус станет «На проверке».', mgr or o.status != 'Выполнен', can_delete_result) }}
    {{ files(sources, 'source', 'Исходники для портфолио', 'Загрузите сюда фото готовой работы, скриншоты и тексты: из них агент соберёт портфолио.', True, True, 'cards') }}
    <div class="box taskbox collapsed" id="sec-tasks">
      <div class="fhead"><h2>Задачи</h2><span class="mute">Всего: {{ tasks|length }} · открыто: {{ tasks|selectattr('status','ne','Выполнена')|selectattr('status','ne','Отменена')|list|length }}</span></div>
      {% if tasks %}
      <table><tr><th></th><th>Задача</th><th>Исполнитель</th><th>Срок</th><th></th></tr>
      {% for t in tasks %}
      <tr>
        <td>
          <form method="post" action="{{ url_for('task_status', tid=t.id) }}" style="margin:0">
            <select name="status" aria-label="Статус задачи" onchange="this.form.submit()" style="width:auto;padding:3px 6px;font-size:12px">
              {% for s in TASK_STATUSES %}<option {{ 'selected' if s == t.status }}>{{ s }}</option>{% endfor %}</select>
          </form>
        </td>
        <td>
          <b>{{ t.title }}</b>{% if t.priority == 1 %} <span class="st soon">!</span>{% elif t.priority == -1 %} <span class="mute">↓</span>{% endif %}
          {% if t.description %}<br><span class="mute" style="font-size:12px">{{ t.description }}</span>{% endif %}
          {% if t.created %}<br><span class="mute" style="font-size:11px">создана {{ t.created[:10] }}{% if t.created_by %} · автор №{{ t.created_by }}{% endif %}</span>{% endif %}
        </td>
        <td class="mute">{{ t.assignee_name or '—' }}</td>
        <td class="mute">{{ t.due or '—' }}</td>
        <td style="white-space:nowrap">
          {% if mgr or t.created_by == user.id or t.assignee_id == user.id %}
          <details class="fmenu"><summary class="ib" title="Ещё" aria-label="Ещё">⋯</summary><div class="fmenu-list">
            <details style="margin:0"><summary style="padding:8px 14px;cursor:pointer;font-size:14px">✎ Редактировать</summary>
              <form method="post" action="{{ url_for('task_edit', tid=t.id) }}" style="padding:8px 14px">
                <label>Название</label><input name="title" value="{{ t.title }}" required>
                <label>Описание</label><textarea name="description" rows="2">{{ t.description or '' }}</textarea>
                <label>Исполнитель</label><select name="assignee"><option value="">Не назначен</option>{% for u in users %}<option value="{{ u.id }}" {{ 'selected' if u.id == t.assignee_id }}>{{ u.full_name }}{% if u.role=='manager' %} (менеджер){% endif %}</option>{% endfor %}</select>
                <div class="row"><div><label>Срок</label><input type="date" name="due" value="{{ t.due or '' }}"></div>
                <div><label>Приоритет</label><select name="priority"><option value="0" {{ 'selected' if t.priority==0 }}>Обычный</option><option value="1" {{ 'selected' if t.priority==1 }}>Высокий</option><option value="-1" {{ 'selected' if t.priority==-1 }}>Низкий</option></select></div></div>
                <button style="margin-top:8px">Сохранить</button>
              </form>
            </details>
            {% if mgr or t.created_by == user.id %}
            <form method="post" action="{{ url_for('task_delete', tid=t.id) }}" onsubmit="return confirm('Удалить задачу?')"><button class="danger">🗑 Удалить</button></form>
            {% endif %}
          </div></details>
          {% endif %}
        </td>
      </tr>
      {% endfor %}
      </table>
      {% else %}<div class="empty">Задач пока нет. Добавьте первую ниже.</div>{% endif %}
      {% if not o.archived %}
      <details style="margin-top:10px"><summary class="mute" style="cursor:pointer">+ Добавить задачу</summary>
        <form method="post" action="{{ url_for('task_add', oid=o.id) }}" style="margin-top:8px">
          <label>Название задачи</label><input name="title" required autofocus>
          <label>Описание (необязательно)</label><textarea name="description" rows="2"></textarea>
          <div class="row">
            <div><label>Исполнитель</label><select name="assignee"><option value="">Не назначен</option>{% for u in users %}<option value="{{ u.id }}" {{ 'selected' if (not mgr and u.id == user.id) or (mgr and u.role=='executor' and loop.first) }}>{{ u.full_name }}{% if u.role=='manager' %} (менеджер){% endif %}</option>{% endfor %}</select></div>
            <div><label>Срок</label><input type="date" name="due"></div>
            <div><label>Приоритет</label><select name="priority"><option value="0">Обычный</option><option value="1">Высокий</option><option value="-1">Низкий</option></select></div>
          </div>
          <button>Добавить задачу</button>
        </form>
      </details>
      {% endif %}
    </div>

    <div class="box collapsible" id="agent">
      <div class="fhead"><button type="button" class="collapse-btn" aria-expanded="true" aria-controls="agent" title="Свернуть/развернуть">▾</button><h2>🤖 ИИ-агент: сборка портфолио</h2></div>
      <div class="sec-body">
      {% if not agent.ready %}<p class="mute">Агент не подключён: {{ 'добавьте ключ API в разделе «ИИ-агент» (меню ☰).' if mgr else 'попросите менеджера добавить ключ API в разделе «ИИ-агент».' }}</p>
      {% elif not o.archived %}
      <form method="post" action="{{ url_for('agent_run', oid=o.id) }}">
        <label>Образец стиля</label><select name="sample_id"><option value="">Без образца (стандартный макет)</option>{% for s in agent.samples %}{% if s.status == 'ready' %}<option value="{{ s.id }}" {{ 'selected' if s.active }}>{{ s.name }}</option>{% endif %}{% endfor %}</select>
        <label>Что учесть (необязательно)</label><textarea name="note" rows="2" placeholder="Например: две страницы, акцент на фирменном стиле"></textarea>
        <label class="chk" style="margin-top:8px"><input type="checkbox" name="use_results" checked> Брать изображения из «Выполненных работ»</label>
        <label class="chk"><input type="checkbox" name="use_materials"> Брать изображения из «Материалов заказа»</label>
        <button {{ 'disabled' if agent.active }}>Собрать портфолио</button>
        <p class="mute" style="margin-bottom:0">Готовые страницы (JPG) сохраняются в папку портфолио этого заказа. Изображения отправляются в Anthropic API для анализа.</p></form>
      {% endif %}
      {% for r in agent.runs %}<div class="run"><div class="mute">{{ r.created|dt }} · {{ r.who }}{% if r.note %} · «{{ r.note }}»{% endif %}{% if r.parent_id %} · доработка{% endif %}</div>
        {% if r.status in ('queued', 'running') %}<p>⏳ <span id="agstep">{{ r.step }}</span></p>
        {% elif r.status == 'error' %}<p style="color:var(--warn)">Ошибка: {{ r.error }}</p>
        {% else %}<p>{{ r.comment }}</p><div class="thumbs">{% for fid in r.ids %}<a href="{{ url_for('download', fid=fid) }}"><img src="{{ url_for('download', fid=fid) }}" alt="Страница {{ loop.index }}"></a>{% endfor %}</div>
          {% if not o.archived and agent.ready %}<form method="post" action="{{ url_for('agent_refine', oid=o.id, rid=r.id) }}" class="row"><input name="note" placeholder="Что поправить? Например: крупнее заголовок" required><button style="margin:0;flex:none" {{ 'disabled' if agent.active }}>Доработать</button></form>{% endif %}{% endif %}
        {% if not o.archived and r.status not in ('queued', 'running') %}<form method="post" action="{{ url_for('agent_run_delete', oid=o.id, rid=r.id) }}" onsubmit="return confirm('Удалить результат вместе с файлами из портфолио?')"><button class="ghost" style="margin-top:8px">Удалить результат</button></form>{% endif %}</div>{% endfor %}
      </div>
    </div>
    {% if agent.active %}<script>(function p(){fetch('{{ url_for("agent_status", oid=o.id) }}').then(function(r){return r.json()}).then(function(j){if(j.active){var e=document.getElementById('agstep');if(e&&j.step)e.textContent=j.step;setTimeout(p,2500)}else{location.reload()}}).catch(function(){setTimeout(p,4000)})})();</script>{% endif %}
    <div id="portfolio">{{ files(portfolio, 'portfolio', 'Портфолио: ' ~ ('✔ добавлено' if portfolio else '✖ не добавлено'), 'Портфолио к этому заказу пока не добавлено. Загрузите примеры работы.', True, True, 'cards') }}</div>
  </div>
  <div>
    {% if cl %}<div class="box"><h2>Клиент</h2><div class="cl">
      {% if cl.photo %}<img class="ph" src="{{ url_for('client_photo', cid=cl.id) }}" alt="">{% endif %}
      <div><b>{% if mgr %}<a href="{{ url_for('client', cid=cl.id) }}">{{ cl.name }}</a>{% else %}{{ cl.name }}{% endif %}</b>
        {% if cl.regular %} <span class="st star">★ Постоянный</span>{% endif %}
        {% if mgr %}<p class="mute">{{ cl.phone or 'Телефон не указан' }}<br>{{ cl.email or 'E-mail не указан' }}
          {% if cl.telegram %}<br>Telegram: <a href="{{ url_for('client_chat', cid=cl.id, kind='tg') }}">{{ cl.telegram }}</a>{% endif %}
          {% if cl.whatsapp %}<br>WhatsApp: <a href="{{ url_for('client_chat', cid=cl.id, kind='wa') }}">{{ cl.whatsapp }}</a>{% endif %}</p>
        {% if cl.notes %}<p style="white-space:pre-wrap;margin:0">{{ cl.notes }}</p>{% endif %}{% endif %}</div></div></div>{% endif %}
    {% if mgr %}<div class="box"><h2>💰 Оплата</h2>
      <div class="moneycards"><div><span class="mute">Стоимость</span><b>{{ o.amount|money }}</b></div>
        <div><span class="mute">Оплачено</span><b>{{ paid|money }}</b></div>
        <div><span class="mute">Остаток</span><b>{{ (o.amount - paid)|money }}</b></div></div>
      <form method="post" action="{{ url_for('order_finance', oid=o.id) }}"><label>Стоимость заказа, ₽</label><div class="row"><input name="amount" value="{{ '%.2f'|format(o.amount or 0) }}"><button style="margin:0;flex:none">Сохранить</button></div></form>
      <form method="post" action="{{ url_for('order_payment', oid=o.id) }}" style="margin-top:10px"><label>Добавить платёж</label>
        <div class="row"><input name="amount" placeholder="Сумма" style="max-width:120px"><input name="note" placeholder="Примечание"><button style="margin:0;flex:none">+</button></div></form>
      {% if rate and seconds %}<p class="mute" style="margin:8px 0 0">Часы по таймерам: {{ (seconds / 3600)|round(2) }} ч · себестоимость: {{ (seconds / 3600 * rate)|money }} · маржа: {{ (o.amount - seconds / 3600 * rate)|money }}</p>{% endif %}
      {% if payments %}<table style="margin-top:10px"><tr><th>Когда</th><th>Сумма</th><th>Прим.</th><th></th></tr>
      {% for p in payments %}<tr><td class="mute" style="font-size:12px">{{ p.created[:16] }}</td><td>{{ p.amount|money }}</td><td class="mute">{{ p.note or '' }}</td>
        <td><form method="post" action="{{ url_for('payment_delete', pid=p.id) }}"><button class="ghost">✕</button></form></td></tr>{% endfor %}</table>{% endif %}
      <p style="margin-bottom:0"><a class="tl" href="{{ url_for('quote_page', oid=o.id) }}" style="display:inline-block;margin-top:10px;padding:5px 10px;border:1px solid var(--line);border-radius:5px">🖨 КП / счёт</a></p></div>{% endif %}
    {% if o.archived %}<div class="box"><h2>📦 Заказ в архиве</h2>
      <p class="mute">С {{ o.archived_at|dt }} · {{ 'автоматически' if o.archive_reason == 'auto' else 'вручную' }}.<br>Файлы можно смотреть и скачивать. Чтобы менять заказ и загружать файлы, восстановите его.</p>
      <p class="path">{{ base }}</p>
      <form method="post" action="{{ url_for('order_restore', oid=o.id) }}"><button>Восстановить заказ</button></form>
      {% if mgr %}<form method="post" action="{{ url_for('order_pack', oid=o.id) }}" onsubmit="return confirm('Сжать все файлы заказа в ZIP (по одному архиву на раздел, в тех же папках)? Исходные файлы будут удалены.')"><button class="ghost" style="margin-top:8px" title="Все файлы заказа в ZIP, по одному архиву на раздел">🗜 Сжать все файлы заказа в ZIP</button></form>
      <form method="post" action="{{ url_for('open_folder', oid=o.id) }}"><button class="ghost" style="margin-top:8px">Открыть папку архива</button></form>
      <form method="post" action="{{ url_for('delete_order', oid=o.id) }}" onsubmit="return confirm('Удалить заказ и его файлы навсегда?')"><button class="ghost" style="margin-top:8px">Удалить навсегда</button></form>{% endif %}</div>{% endif %}
    {% if mgr and not o.archived %}
    <form class="box" method="post" action="{{ url_for('edit', oid=o.id) }}"><h2>Заказ №{{ o.id }}</h2>
      <label>Название</label><input name="title" value="{{ o.title }}" required>
      <label>Клиент</label><select name="client_id"><option value="">Не выбран</option>{% for c in cls %}<option value="{{ c.id }}" {{ 'selected' if c.id == o.client_id }}>{{ '★ ' if c.regular }}{{ c.name }}</option>{% endfor %}</select>
      <label>Исполнитель</label><select name="assignee"><option value="">Не назначен</option>{% for e in execs %}<option value="{{ e.id }}" {{ 'selected' if e.id == o.assignee_id }}>{{ e.full_name }}</option>{% endfor %}</select>
      <label>Источник</label><select name="source"><option value="">Не указан</option>{% for s in ORDER_SOURCES %}<option {{ 'selected' if o.source == s }}>{{ s }}</option>{% endfor %}</select>
      <label>Срок сдачи</label><input type="date" name="deadline" value="{{ o.deadline or '' }}">
      <label>Статус</label><select name="status">{% for s in statuses %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}</select>
      <label>Описание и требования</label><textarea name="description" rows="6">{{ o.description or '' }}</textarea>
      <button>Сохранить</button><p class="mute">Создан {{ o.created }}</p><p class="path">{{ base }}</p></form>
    <form method="post" action="{{ url_for('open_folder', oid=o.id) }}"><button class="ghost" style="margin-bottom:12px">Открыть папку заказа</button></form>
    {% if user.role == 'manager' %}<form method="post" action="{{ url_for('share_order', oid=o.id) }}"><button class="ghost" style="margin-bottom:12px">Поделиться с клиентом (ссылка)</button></form>{% endif %}
    <div id="share" style="margin-bottom:12px;padding:10px;background:var(--panel);border:1px solid var(--line);border-radius:8px">
      <b>Ссылка для клиента</b>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px">
        <input id="shareUrlInput" value="{{ share_url }}" readonly style="flex:1;min-width:200px;padding:4px 6px;border:1px solid var(--line);border-radius:4px;font-size:12px;background:var(--bg);color:var(--ink)">
        <button type="button" class="ghost" style="color:var(--ink)" onclick="copyShareUrl()">Копировать</button>
        <span id="shareCopied" style="color:var(--accent);font-size:12px;display:none">Скопировано!</span>
      </div>
      <p class="mute" style="margin:6px 0">
        {% if o.share_revoked %}<span style="color:var(--warn)">Ссылка отключена.</span>
        {% elif o.share_expires %}Действует до {{ o.share_expires }}.
        {% else %}Бессрочная ссылка.{% endif %}
        {% if o.share_pin_hash %} Защищена кодом.{% endif %}
        <a href="{{ url_for('share_log', oid=o.id) }}">Журнал доступа</a>
      </p>
      <details><summary class="mute" style="cursor:pointer">Настроить доступ</summary>
        <form method="post" action="{{ url_for('share_settings', oid=o.id) }}" style="margin-top:8px">
          <div class="row"><div><label>Действует, дней (0 — бессрочно)</label><input name="days" type="number" min="0" max="3650" value="0"></div>
            <div><label>Код доступа (пусто — без кода)</label><input name="pin" placeholder="например, 1234"></div></div>
          <label class="chk"><input type="checkbox" name="revoke" {{ 'checked' if o.share_revoked }}> Отключить ссылку</label>
          <label class="chk"><input type="checkbox" name="clear_pin"> Убрать код доступа</label>
          <button>Сохранить настройки ссылки</button></form></details>
    </div>
    <script>function copyShareUrl(){var i=document.getElementById('shareUrlInput');i.select();var ok=false;try{if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(i.value);ok=true}}catch(e){}if(!ok){try{ok=document.execCommand('copy')}catch(e){ok=false}}var s=document.getElementById('shareCopied');if(ok){s.style.display='inline';setTimeout(function(){s.style.display='none'},2000)}else{prompt('Скопируйте ссылку:',i.value)}}</script>
    <form method="post" action="{{ url_for('export_order', oid=o.id) }}"><button class="ghost" style="margin-bottom:12px">Экспорт в ZIP</button></form>
    <form method="post" action="{{ url_for('delete_order', oid=o.id) }}" onsubmit="return confirm('Удалить заказ и все его файлы на диске?')"><button class="ghost">Удалить заказ вместе с папкой</button></form>
    <div class="box" style="margin-top:20px"><h2>📦 Архив</h2><p class="mute">{{ arch_note }}</p>
      <form method="post" action="{{ url_for('order_archive', oid=o.id) }}" onsubmit="return confirm('Отправить заказ в архив? Файлы переедут в папку архива, заказ можно будет восстановить.')"><button>Отправить в архив</button></form>
      <form method="post" action="{{ url_for('order_keep', oid=o.id) }}"><button class="ghost" style="margin-top:8px">{{ 'Снять закрепление' if o.keep else 'Не архивировать автоматически' }}</button></form></div>
    {% else %}
    <div class="box"><h2>Заказ №{{ o.id }}: {{ o.title }}</h2>
      <p class="mute">Срок: {{ o.deadline or '—' }}<br>Статус: <span class="st st-{{ o.status }}">{{ o.status }}</span></p>
      <p style="white-space:pre-wrap">{{ o.description or 'Описание не заполнено.' }}</p>
      {% if o.archived %}{% elif o.status != 'Выполнен' %}<form method="post" action="{{ url_for('set_status', oid=o.id) }}" class="row">
        <select name="status">{% for s in ['В работе', 'На проверке'] %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}</select><button style="margin:0">Сменить статус</button></form>
      {% else %}<p class="mute">Заказ принят менеджером.</p>{% endif %}
    </div>
    {% endif %}
  </div>
</div>
{% endif %}
</main>
{% if view == 'order' %}
<div id="viewer" class="viewer" hidden role="dialog" aria-modal="true" aria-label="Просмотр файла">
  <div class="v-bar"><span id="v-title"></span><span id="v-count" class="mute"></span><span id="v-info" class="mute"></span><span class="v-sp"></span>
    {% if local %}<button type="button" id="v-open">🖥 Открыть на компьютере</button>{% endif %}<a id="v-dl" href="#">⬇ Скачать</a><button type="button" id="v-close" aria-label="Закрыть">✕</button></div>
  <button type="button" class="v-nav v-prev" aria-label="Предыдущий">‹</button><div id="v-body"></div><button type="button" class="v-nav v-next" aria-label="Следующий">›</button>
</div>
<script>
(function(){
function $(s,r){return (r||document).querySelector(s)}function $$(s,r){return Array.prototype.slice.call((r||document).querySelectorAll(s))}
function mark(sec){$$('.fmode button',sec).forEach(function(b){b.classList.toggle('on',b.dataset.m===sec.dataset.mode)})}
$$('.fsec').forEach(function(sec){
  var key='fmode:'+sec.dataset.kind,saved=null;try{saved=localStorage.getItem(key)}catch(e){}
  if(saved)sec.dataset.mode=saved;mark(sec);
  $$('.fmode button',sec).forEach(function(b){b.onclick=function(){sec.dataset.mode=b.dataset.m;try{localStorage.setItem(key,b.dataset.m)}catch(e){}mark(sec)}});
  var grid=$('.fgrid',sec),s=$('.fsearch',sec),so=$('.fsort',sec),bar=$('.bulkbar',sec);
  function apply(){if(!grid)return;var q=(s?s.value:'').toLowerCase(),items=$$('.fitem',grid);
    items.forEach(function(i){i.style.display=i.dataset.name.indexOf(q)>-1?'':'none'});
    if(so){var k=so.value;items.sort(function(a,b){if(k==='name')return a.dataset.name.localeCompare(b.dataset.name);if(k==='size')return b.dataset.size-a.dataset.size;var d=a.dataset.id-b.dataset.id;return k==='old'?d:-d});items.forEach(function(i){grid.appendChild(i)})}}
  if(s)s.oninput=apply;if(so)so.onchange=apply;
  function upd(){if(!bar)return;var sel=$$('.fsel',sec).filter(function(c){return c.checked});bar.hidden=!sel.length;$('.bcount',bar).textContent='Выбрано: '+sel.length;
    var vis=$$('.fsel',sec).filter(function(c){return c.closest('.fitem').style.display!=='none'});$('.fall',bar).checked=vis.length>0&&vis.every(function(c){return c.checked})}
  sec.addEventListener('change',function(e){var t=e.target;
    if(t.classList.contains('fsel')){t.closest('.fitem').classList.toggle('picked',t.checked);upd()}
    else if(t.classList.contains('fall')){$$('.fsel',sec).forEach(function(c){if(c.closest('.fitem').style.display!=='none'){c.checked=t.checked;c.closest('.fitem').classList.toggle('picked',c.checked)}});upd()}});
  var form=$('.dropform',sec);
  if(form){var inp=$('input[type=file]',form),prog=$('.prog',form);
    function send(files){if(!files||!files.length)return;var fd=new FormData();for(var i=0;i<files.length;i++)fd.append('files',files[i]);
      var x=new XMLHttpRequest();x.open('POST',form.action);x.setRequestHeader('X-Requested-With','XMLHttpRequest');prog.hidden=false;
      x.upload.onprogress=function(e){if(e.lengthComputable){var p=Math.round(e.loaded*100/e.total);$('i',prog).style.width=p+'%';$('span',prog).textContent=p+'%'}};
      x.onload=function(){location.hash='sec-'+sec.dataset.kind;location.reload()};x.onerror=function(){alert('Ошибка загрузки файлов');prog.hidden=true};x.send(fd)}
    form.addEventListener('submit',function(e){e.preventDefault();send(inp.files)});
    function hasFiles(e){return e.dataTransfer&&Array.prototype.indexOf.call(e.dataTransfer.types,'Files')>-1}
    ['dragenter','dragover'].forEach(function(n){sec.addEventListener(n,function(e){if(hasFiles(e)){e.preventDefault();sec.classList.add('dragging')}})});
    sec.addEventListener('dragleave',function(e){if(!sec.contains(e.relatedTarget))sec.classList.remove('dragging')});
    sec.addEventListener('drop',function(e){sec.classList.remove('dragging');if(hasFiles(e)){e.preventDefault();send(e.dataTransfer.files)}})}
});
$$('details.fmenu').forEach(function(d){                // меню «⋯» не обрезается прокруткой списка файлов
  var l=d.querySelector('.fmenu-list'),s=d.querySelector('summary');
  function place(){var r=s.getBoundingClientRect(),h=l.offsetHeight;
    l.style.position='fixed';l.style.left='auto';l.style.right=(window.innerWidth-r.right)+'px';
    l.style.top=(r.bottom+4+h>window.innerHeight-8?Math.max(8,r.top-h-4):r.bottom+4)+'px'}
  d.addEventListener('toggle',function(){if(!d.open){l.style.position='';l.style.top='';l.style.right='';return}place()});
  var g=d.closest('.fgrid');if(g)g.addEventListener('scroll',function(){d.open=false},{passive:true})});
var V=$('#viewer'),body=$('#v-body'),cur=[],idx=0;
function show(){var it=cur[idx],k=it.dataset.kind,el;body.innerHTML='';$('#v-title').textContent=it.dataset.title;$('#v-count').textContent=(idx+1)+' из '+cur.length;$('#v-dl').href=it.dataset.dl;$('#v-info').textContent='';
  if(k==='image'||k==='svg'||k==='raster'){el=document.createElement('img');el.src=k==='raster'?it.dataset.big:it.dataset.view;el.className='v-img';el.onclick=function(){el.classList.toggle('zoom')};
    el.onload=function(){$('#v-info').textContent=el.naturalWidth+'×'+el.naturalHeight+' px'};el.onerror=function(){body.innerHTML='<p class="v-msg">Не удалось показать файл. PSD и AI видны, только если в них сохранён композит (PSD) или совместимость с PDF (AI). Файл можно скачать или открыть на компьютере.</p>'}}
  else if(k==='pdf'){el=document.createElement('iframe');el.src=it.dataset.view;el.className='v-frame'}
  else if(k==='video'){el=document.createElement('video');el.src=it.dataset.view;el.controls=true;el.className='v-media'}
  else if(k==='audio'){el=document.createElement('audio');el.src=it.dataset.view;el.controls=true}
  else if(k==='text'){el=document.createElement('pre');el.className='v-text';el.textContent='Загрузка…';
    fetch(it.dataset.text).then(function(r){if(!r.ok)throw 0;return r.text()}).then(function(t){el.textContent=t||'(файл пуст)'}).catch(function(){el.textContent='Не удалось прочитать файл.'})}
  else{el=document.createElement('p');el.className='v-msg';el.textContent='Просмотр этого типа файла недоступен. Его можно скачать или открыть на компьютере.'}
  body.appendChild(el)}
function step(d){idx=(idx+d+cur.length)%cur.length;show()}
function closeV(){V.hidden=true;body.innerHTML='';document.body.classList.remove('noscroll')}
document.addEventListener('click',function(e){
  var t=e.target.closest('[data-open-viewer]');
  if(t){e.preventDefault();var item=t.closest('.fitem');cur=$$('.fitem',item.closest('.fsec')).filter(function(i){return i.style.display!=='none'});idx=cur.indexOf(item);show();V.hidden=false;document.body.classList.add('noscroll');return}
  $$('details.fmenu[open]').forEach(function(d){if(!d.contains(e.target))d.removeAttribute('open')})});
$('#v-close').onclick=closeV;$('.v-prev').onclick=function(){step(-1)};$('.v-next').onclick=function(){step(1)};
V.addEventListener('click',function(e){if(e.target===V||e.target===body)closeV()});
document.addEventListener('keydown',function(e){if(V.hidden)return;if(e.key==='Escape')closeV();else if(e.key==='ArrowLeft')step(-1);else if(e.key==='ArrowRight')step(1)});
var ob=$('#v-open');if(ob)ob.onclick=function(){fetch(cur[idx].dataset.open,{method:'POST',headers:{'X-Requested-With':'XMLHttpRequest'}}).then(function(r){return r.json()}).then(function(j){if(!j.ok)alert(j.msg)}).catch(function(){alert('Не удалось открыть файл')})};
window.copyPath=function(b){var p=b.dataset.path;(navigator.clipboard?navigator.clipboard.writeText(p):Promise.reject()).then(function(){b.textContent='✔ Скопировано'},function(){prompt('Путь к файлу:',p)})};
window.renameFile=function(b){var n=prompt('Новое имя файла',b.dataset.name);if(n&&n!==b.dataset.name){b.form.querySelector('input[name=name]').value=n;b.form.submit()}};
// автообновление: файлы, добавленные или удалённые прямо в папке заказа, появляются здесь сами
var SIG='{{ fsig }}',SURL='{{ url_for("files_sig", oid=o.id) }}';
function busy(){return !V.hidden||$$('.prog').some(function(p){return !p.hidden})||$$('.fsel').some(function(c){return c.checked})||$$('details.fmenu[open]').length>0||$$('input[type=file]').some(function(i){return i.files&&i.files.length})||$$('input:not([type=file]):not([type=checkbox]),textarea').some(function(i){return i.value!==i.defaultValue})}
function poll(){if(document.hidden)return;fetch(SURL,{headers:{'X-Requested-With':'XMLHttpRequest'},cache:'no-store'}).then(function(r){return r.json()}).then(function(j){if(j&&j.sig&&j.sig!==SIG&&!busy())location.reload()}).catch(function(){})}
setInterval(poll,5000);document.addEventListener('visibilitychange',function(){if(!document.hidden)poll()});
})();
</script>
{% endif %}
{% if view in ('index', 'portfolio') or (view == 'archive' and tab == 'archived') %}<script>
(function(){var SIG=null,U='{{ url_for("files_sig_all") }}';
function dirty(){
 return Array.prototype.some.call(document.querySelectorAll('input[type=checkbox]'),function(c){return c.checked!==c.defaultChecked})||Array.prototype.some.call(document.querySelectorAll('input:not([type=checkbox]):not([type=file]),textarea'),function(i){return i.value!==i.defaultValue})||Array.prototype.some.call(document.querySelectorAll('input[type=file]'),function(i){return i.files&&i.files.length})}
function poll(){if(document.hidden)return;fetch(U,{headers:{'X-Requested-With':'XMLHttpRequest'},cache:'no-store'}).then(function(r){return r.json()}).then(function(j){if(!j||!j.sig)return;if(SIG===null)SIG=j.sig;else if(j.sig!==SIG&&!dirty())location.reload()}).catch(function(){})}
document.addEventListener('click',function(e){var tr=e.target.closest('tr[data-href]');
 if(!tr||e.target.closest('a,button,input,select,textarea,label,form,summary'))return;location.href=tr.dataset.href});
poll();setInterval(poll,10000);document.addEventListener('visibilitychange',function(){if(!document.hidden)poll()});})();
</script>{% endif %}
<script>document.addEventListener('keydown',function(e){
 if(e.target && (e.target.tagName==='INPUT' || e.target.tagName==='TEXTAREA' || e.target.tagName==='SELECT')) return;
 if((e.ctrlKey||e.metaKey) && (e.key==='k' || e.key==='K')){ e.preventDefault(); if(window.openCmdk)window.openCmdk(); else { var q=document.querySelector('input[name="q"]'); if(q){q.focus();q.select()} } }
 if(e.key==='/'){ e.preventDefault(); var q2=document.querySelector('input[name="q"]'); if(q2){q2.focus();q2.select()} }
 if(e.key==='n' || e.key==='N'){ var nb=document.querySelector('.newbtn'); if(nb){ e.preventDefault(); nb.click() } }
 if(e.key==='Escape'){ document.querySelectorAll('dialog[open]').forEach(function(d){d.close()}) }
});</script>
<style>
body.dark{background:#1a1a1a;color:#e0e0e0}
body.dark .box,body.dark table,body.dark .card{background:#2a2a2a;color:#e0e0e0}
body.dark a{color:#6ab0ff}
body.dark input,body.dark select,body.dark textarea{background:#333;color:#e0e0e0;border-color:#555}
body.dark .mute{color:#999}
body.dark .st{background:#333}
</style>
<script>document.addEventListener('DOMContentLoaded',function(){var t=localStorage.getItem('theme');if(t==='dark')document.body.classList.add('dark')});
function toggleTheme(){document.body.classList.toggle('dark');localStorage.setItem('theme',document.body.classList.contains('dark')?'dark':'light')}</script>
<button onclick="toggleTheme()" style="position:fixed;bottom:12px;right:12px;z-index:999;padding:6px 10px;border-radius:8px;border:1px solid #ccc;background:#fff;cursor:pointer" title="Тёмная тема">🌙</button>
{% if msgs is defined %}<div class="box" id="chat" style="margin-top:12px">
  <h2>Обсуждение с клиентом</h2>
  <div style="max-height:260px;overflow-y:auto;border:1px solid #ddd;border-radius:8px;padding:8px;margin:8px 0">
  {% for m in msgs %}<div style="padding:4px 8px;margin:4px 0;border-radius:8px;max-width:85%;{% if m.author_type=='manager' %}margin-left:auto;background:#e8f0fe{% else %}background:#f1f1f1{% endif %}">
    <b>{{ m.author_name }}</b> <span class="mute">{{ m.created }}</span><br>{{ m.text }}</div>{% endfor %}
  </div>
  {% if qreplies %}<div style="display:flex;gap:6px;flex-wrap:wrap;margin:6px 0">{% for q in qreplies %}<button type="button" class="ghost" style="color:var(--ink);font-size:12px" onclick='document.getElementById("chattext").value={{ q.text|tojson }}'>{{ q.text[:38] }}{{ '…' if q.text|length > 38 }}</button>{% endfor %}</div>{% endif %}
  <form method="post" action="{{ url_for('add_message', oid=o.id) }}"><textarea id="chattext" name="text" rows="2" style="width:100%;padding:4px" placeholder="Сообщение клиенту..."></textarea><br><button type="submit" style="margin-top:4px">Отправить</button></form>
  <details style="margin-top:6px"><summary class="mute" style="cursor:pointer">＋ Сохранить быстрый ответ</summary>
    <form method="post" action="{{ url_for('quick_reply_add') }}" class="row" style="margin-top:6px"><input name="text" placeholder="Например: Макет готов, посмотрите, пожалуйста" required><button style="margin:0;flex:none">Сохранить</button></form>
    {% for q in qreplies %}<form method="post" action="{{ url_for('quick_reply_delete', qid=q.id) }}" style="display:inline"><button class="ghost" style="font-size:11px;margin-top:4px">✕ {{ q.text[:30] }}</button></form>{% endfor %}
  </details>
</div>{% endif %}
{% if anns is defined and anns %}<div class="box" id="notes" style="margin-top:12px">
  <h2>Замечания клиента на макетах</h2>
  {% for a in anns %}<div style="display:flex;gap:10px;align-items:flex-start;border-bottom:1px solid var(--line);padding:8px 0">
    <div style="flex:1"><b>{{ a.fname }}</b> <span class="mute">· точка {{ a.x|round(0)|int }}% / {{ a.y|round(0)|int }}% · {{ a.created }}</span><br>{{ a.text }}</div>
    <form method="post" action="{{ url_for('annotation_delete', oid=o.id, aid=a.id) }}"><button class="ghost">✕</button></form></div>{% endfor %}
</div>{% endif %}
{% if user %}<dialog id="cmdk" class="dlg" style="width:min(560px,94vw)">
  <div class="dlg-h"><h2>Поиск и переход</h2><button type="button" class="dlg-x" onclick="this.closest('dialog').close()">✕</button></div>
  <input id="cmdk-q" placeholder="Заказ, клиент, сотрудник…" autocomplete="off">
  <div id="cmdk-list" style="margin-top:8px;max-height:50vh;overflow:auto"></div>
  <p class="mute" style="margin-bottom:0">Ctrl+K — открыть, Enter — перейти, Esc — закрыть</p>
</dialog>
<script>
window.openCmdk=function(){var d=document.getElementById('cmdk');if(!d)return;d.showModal();var q=document.getElementById('cmdk-q');q.value='';document.getElementById('cmdk-list').textContent='';q.focus()};
(function(){var d=document.getElementById('cmdk'),q=document.getElementById('cmdk-q'),l=document.getElementById('cmdk-list');if(!d)return;
q.addEventListener('input',function(){var v=q.value.trim();l.textContent='';if(v.length<2)return;
fetch('/api/search?q='+encodeURIComponent(v)).then(function(r){return r.json()}).then(function(j){l.textContent='';(j.items||[]).forEach(function(it){var a=document.createElement('a');a.href=it.url;var b=document.createElement('b');b.textContent=it.label;a.appendChild(b);if(it.hint){var s=document.createElement('small');s.textContent=' '+it.hint;a.appendChild(s)}l.appendChild(a)})}).catch(function(){})});
q.addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();var a=l.querySelector('a');if(a)location.href=a.getAttribute('href')}});
})();
</script>{% endif %}
<script>if('serviceWorker' in navigator){navigator.serviceWorker.register('/sw.js').catch(function(){})}</script>
</body></html>"""


def free_port(host, port):
    import socket
    for p in range(port, port + 20):
        with socket.socket() as sk:
            if sk.connect_ex(("127.0.0.1", p)) != 0: return p
    return port


def report_error(text):
    """Ошибку видно и без консоли: в файле error.log и в окне сообщения Windows."""
    try: (BASE / "error.log").write_text(text, encoding="utf-8")
    except OSError: pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text[-1500:] + f"\n\nПодробности: {BASE / 'error.log'}", "Панель заказов - ошибка", 0x10)
    except Exception:
        try: input("\nОШИБКА (текст выше). Нажмите Enter...")
        except Exception: pass


def main():
    global RUN_HOST, RUN_PORT
    # без консоли (--noconsole) stdout/stderr отсутствуют - уводим их в файл
    if sys.stdout is None: sys.stdout = open(BASE / "app.log", "a", encoding="utf-8")
    if sys.stderr is None: sys.stderr = sys.stdout
    init_db(); threading.Thread(target=auto_backup, daemon=True).start(); threading.Thread(target=scheduled_backup_loop, daemon=True).start(); start_archive_scheduler(); start_file_sync(); threading.Thread(target=reminder_loop, daemon=True).start()
    try: (BASE / "update").mkdir(exist_ok=True)
    except OSError: pass
    # проверка обновлений из локальной папки STORAGE_ROOT/updates
    try:
        upd = check_for_update()
        if upd:
            new_ver, new_exe = upd
            import ctypes
            res = ctypes.windll.user32.MessageBoxW(0, f"Найдено обновление {new_ver}. Обновить сейчас?", "Панель заказов", 0x00000004 | 0x00000040)
            if res == 6:  # IDYES
                apply_update(new_exe)
    except Exception:
        pass
    host = cfg("HOST", "127.0.0.1")
    port = free_port(host, int(cfg("PORT", "5000")))
    RUN_HOST, RUN_PORT = host, port
    url = f"http://127.0.0.1:{port}"
    info = [f"Программа лежит в: {BASE}",
            f"config.txt: {'найден' if CONFIG_FILE.exists() else 'НЕ НАЙДЕН'} ({CONFIG_FILE})",
            f"Папка хранилища: {STORAGE_ROOT}"]
    if STORAGE_NOTE: info.append(STORAGE_NOTE)
    if host == "0.0.0.0": info.append("Адреса для других устройств: " + ", ".join(a["url"] for a in lan_addresses(port)))
    print("\n".join(info))
    try: (BASE / "startup.log").write_text("\n".join(info) + "\n", encoding="utf-8")
    except OSError: pass

    webview = None
    if cfg("WINDOW", "1") != "0":
        try: import webview
        except ImportError: print("pywebview не установлен (pip install pywebview) - открываю браузер")

    if webview is None:                                   # запасной вариант: браузер
        print(f"Панель заказов: {url}\nНе закрывайте это окно, пока работаете.")
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
        app.run(host=host, port=port, debug=False)
        return

    from werkzeug.serving import make_server              # отдельное окно без браузера
    srv = make_server(host, port, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try: webview.settings["ALLOW_DOWNLOADS"] = True      # скачивание файлов с диалогом сохранения
    except Exception: pass
    webview.create_window("Панель заказов", url, width=1280, height=820, min_size=(900, 600), js_api=JsApi())
    webview.start()                                       # вернётся, когда окно закроют
    try: srv.shutdown()
    except Exception: pass
    if FROZEN:                                            # сразу завершаем процесс: без зависших потоков окна,
        for s in (sys.stdout, sys.stderr):                # чтобы временную папку _MEI можно было удалить
            try: s.flush()
            except Exception: pass
        os._exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback; report_error(traceback.format_exc())
