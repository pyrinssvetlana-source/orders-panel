"""
Панель заказов v2: вход по паролю, роли «менеджер» и «исполнитель»,
уведомления о сроках, файлы по папкам заказов на выбранном диске.

Настройки (в config.txt рядом с программой или в переменных окружения):
    STORAGE_ROOT=D:\\Заказы
    HOST=127.0.0.1      (0.0.0.0 - доступ для всей сети)
    PORT=5000
"""
import os, re, sys, time, io, json, hashlib, hmac, base64, subprocess, shutil, socket, sqlite3, secrets, threading, webbrowser, zipfile
try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature as _InvalidSig
    _CRYPTO_OK = True
except Exception:
    Ed25519PublicKey = None
    _InvalidSig = Exception
    _CRYPTO_OK = False
import html as _html
import logging
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from logging.handlers import RotatingFileHandler
from datetime import datetime, date, timedelta, timezone
from contextlib import closing
from functools import wraps
from pathlib import Path
from flask import (Flask, g, render_template_string, request, redirect,
                   url_for, send_file, abort, flash, session, get_flashed_messages, Response)
from werkzeug.security import generate_password_hash, check_password_hash
from orders_format import human, fmt_time, fmt_date, parse_money

BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent

APP_DATA = Path(os.environ.get("APPDATA") or (Path.home() / ".config")) / "OrdersPanel"
INSTALLED = (BASE / "installed.flag").is_file()   # этот файл кладёт установщик
# Установленная программа всегда хранит данные в %APPDATA%\OrdersPanel.
# Портативный режим: если папка программы доступна для записи, данные лежат рядом с exe.
if INSTALLED or not os.access(str(BASE), os.W_OK):
    DATA_ROOT = APP_DATA
else:
    DATA_ROOT = BASE
DATA_ROOT.mkdir(parents=True, exist_ok=True)

CONFIG_FILE = BASE / "config.txt"

_CONFIG_CACHE = {"mtime": None, "text": ""}

def read_config_text():
    """config.txt может быть в UTF-8 или в ANSI (cp1251) - читаем оба варианта."""
    try:
        mtime = CONFIG_FILE.stat().st_mtime_ns
        if _CONFIG_CACHE["mtime"] == mtime: return _CONFIG_CACHE["text"]
        raw = CONFIG_FILE.read_bytes()
    except OSError: return ""
    text = ""
    for enc in ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(enc); break
        except UnicodeDecodeError: pass
    _CONFIG_CACHE.update(mtime=mtime, text=text)
    return text

SETTINGS = Path(os.environ.get("APPDATA") or Path.home() / ".config") / "OrdersPanel" / "settings.json"
_SETTINGS_CACHE = {"mtime": None, "data": {}}
_SETTINGS_LOCK = threading.Lock()

def load_settings():
    """Настройки читаются с диска только при изменении файла."""
    try: mtime = SETTINGS.stat().st_mtime_ns
    except OSError: return {}
    with _SETTINGS_LOCK:
        if _SETTINGS_CACHE["mtime"] == mtime:
            return dict(_SETTINGS_CACHE["data"])
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if not isinstance(data, dict): data = {}
    except (OSError, ValueError):
        data = {}
    with _SETTINGS_LOCK:
        _SETTINGS_CACHE["mtime"] = mtime
        _SETTINGS_CACHE["data"] = data
    return dict(data)

def save_settings(d):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    with _SETTINGS_LOCK:
        _SETTINGS_CACHE["data"] = dict(d)
        try: _SETTINGS_CACHE["mtime"] = SETTINGS.stat().st_mtime_ns
        except OSError: _SETTINGS_CACHE["mtime"] = None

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
STORAGE_ROOT = Path(cfg("STORAGE_ROOT", str(DATA_ROOT / "storage"))).resolve()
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
ROLES = {"owner": "Владелец", "manager": "Менеджер", "executor": "Исполнитель", "viewer": "Наблюдатель"}
SOON_DAYS = 2
APP_VERSION = "3.23.0"
APP_STARTED = datetime.now()
SCHEMA_VERSION = 8                                     # версия схемы БД (см. MIGRATIONS)
MIGRATIONS = {
    1: "базовая схема",
    2: "3.10: документы, деньги, безопасность",
    3: "3.11: отчёты по периодам, поиск, оплата, заявки, бот",
    4: "3.14: права менеджеров, ответы клиентов, IMAP, шаблоны сообщений",
    5: "3.14: система подписки/лицензии (trial, ключи, machine binding)",
    6: "3.17.2: журнал действий владельца",
    7: "3.17.3: режим только чтения, архив диагностики",
    8: "3.23: шаблоны заказов с задачами и позициями, аудит изменений",
}
SOON_ARCHIVE_DAYS = 7                                # за сколько дней показывать «Скоро в архив»

app = Flask(__name__)
app.jinja_env.globals["ORDER_SOURCES"] = ORDER_SOURCES
if not KEY_PATH.exists(): KEY_PATH.write_text(secrets.token_hex(32))
app.secret_key = KEY_PATH.read_text()
app.config.update(MAX_CONTENT_LENGTH=2 * 1024**3, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SECURE=str(cfg("COOKIE_SECURE", "0")).strip() == "1")
app.permanent_session_lifetime = timedelta(hours=max(1, int(cfg("SESSION_HOURS", "12") or 12)))
app.config["PERMANENT_SESSION_LIFETIME"] = app.permanent_session_lifetime

# ---------- журнал ----------
log = logging.getLogger("orderspanel")

def setup_logging():
    """Один журнал с ротацией вместо четырёх файлов и print()."""
    if log.handlers: return
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    try:
        h = RotatingFileHandler(BASE / "app.log", maxBytes=2 * 1024 * 1024, backupCount=5, encoding="utf-8")
        h.setFormatter(fmt); log.addHandler(h)
    except OSError: pass
    if sys.stderr is not None:
        s = logging.StreamHandler(); s.setFormatter(fmt); log.addHandler(s)
    app.logger.handlers = list(log.handlers)
    app.logger.setLevel(logging.INFO)

# ---------- защита форм (CSRF) ----------
def csrf_token():
    return session.get("_csrf", "")
app.jinja_env.globals["csrf_token"] = csrf_token

# клиентские страницы и вебхуки живут без входа: их защищают токены в ссылке и лимиты
CSRF_SAFE_PREFIX = ("/s/", "/c/", "/pay/", "/intake/", "/brief", "/login/storage")

def csrf_field():
    t = csrf_token()
    return f'<input type="hidden" name="_csrf" value="{t}">' if t else ""

@app.before_request
def csrf_protect():
    """Меняющие данные формы без токена отклоняются."""
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"): return
    if app.config.get("TESTING"): return
    if any(request.path.startswith(p) for p in CSRF_SAFE_PREFIX): return
    if request.mimetype == "application/json":
        sent = request.headers.get("X-CSRF-Token", "")
    elif request.mimetype in ("application/x-www-form-urlencoded", "multipart/form-data"):
        sent = request.form.get("_csrf", "")
    else:
        return
    tok = session.get("_csrf", "")
    if not tok or not sent or not secrets.compare_digest(sent, tok):
        log.warning("Отклонён запрос без CSRF-токена: %s %s", request.method, request.path)
        abort(403)

@app.after_request
def csrf_inject(resp):
    """Добавляет скрытое поле с токеном во все POST-формы страницы."""
    if request.method != "GET" or resp.direct_passthrough: return resp
    if not (resp.mimetype or "").startswith("text/html"): return resp
    if any(request.path.startswith(p) for p in CSRF_SAFE_PREFIX): return resp
    tok = csrf_token()
    if not tok: return resp
    try: html = resp.get_data(as_text=True)
    except Exception: return resp
    if "<form" not in html: return resp
    field = f'<input type="hidden" name="_csrf" value="{tok}">'
    new = re.sub(r"<form\b[^>]*\bmethod\s*=\s*[\"']?post\b[^>]*>", lambda m: m.group(0) + field, html, flags=re.I)
    if new != html: resp.set_data(new)
    return resp


# ---------- база ----------
DB_TIMEOUT = 20                                     # секунд ожидания, если базу занял другой поток
DB_JOURNAL = (os.environ.get("ORDERS_SQLITE_JOURNAL") or "WAL").upper()

def _connect(path):
    """Подключение к SQLite: ждём блокировку, а не падаем, и держим журнал WAL."""
    c = sqlite3.connect(path, timeout=DB_TIMEOUT)
    c.row_factory = sqlite3.Row
    try:
        c.execute(f"PRAGMA busy_timeout={int(DB_TIMEOUT * 1000)}")
        c.execute(f"PRAGMA journal_mode={DB_JOURNAL}")
        c.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.DatabaseError:
        pass                                        # сетевой диск: работаем как раньше, без WAL
    return c

def db():
    if "db" not in g:
        g.db = _connect(DB_PATH)
    return g.db

@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d: d.close()

# ---------- система подписки/лицензий ----------
# Публичный ключ Ed25519 для проверки лицензионных ключей OPS2 (приватный ключ только у вендора).
LICENSE_PUBLIC_KEY_B64 = "WlGE5E7l47dD1pNyNqk4pL/GOZT9nd+hHM57ge2euqE="
# Отдельный открытый ключ для подписи обновлений. Закрытый ключ хранится только у вендора
# (keygen/keys/update_private.pem) и передаётся в сборку секретом ORDERS_PANEL_KEY_PEM.
UPDATE_PUBLIC_KEY_B64 = "XDqfehcerD2P+e3Z/KLcFSPtZVDB7Vr2SrUHjwJAUWc="
LICENSE_WHITELIST = ("static", "pwa_manifest", "pwa_sw", "pwa_icon", "login", "setup",
                     "login_storage", "activate", "license_status", "settings_license_page")

_MACHINE_ID = None

def machine_id():
    """Стабильный идентификатор машины (без внешних зависимостей). Считается один раз за запуск."""
    global _MACHINE_ID
    if _MACHINE_ID: return _MACHINE_ID
    try:
        import platform, uuid
        parts = [platform.node(), platform.system(), platform.machine(), platform.processor()]
        try:
            mac = ":".join(["%02x" % ((uuid.getnode() >> (8 * i)) & 0xff) for i in reversed(range(6))])
            parts.append(mac)
        except Exception:
            pass
        try:
            if platform.system() == "Windows":
                import subprocess
                out = subprocess.check_output(["vol", "C:"], text=True, stderr=subprocess.DEVNULL, shell=True)
                parts.append(out.strip())
        except Exception:
            pass
        raw = "|".join(str(p) for p in parts)
        _MACHINE_ID = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    except Exception:
        _MACHINE_ID = hashlib.sha256(str(time.time()).encode()).hexdigest()[:24]
    return _MACHINE_ID

def _parse_iso(s):
    if not s: return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        try:
            return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None

def _b64url(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")

def _b64url_dec(s):
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)

# ---------- многоуровневое хранение лицензии (БД + файлы + реестр) ----------
def _license_external_paths():
    paths = [STORAGE_ROOT / ".license"]
    try:
        if APP_DATA.resolve() != STORAGE_ROOT.resolve():
            paths.append(APP_DATA / ".license")
    except Exception:
        paths.append(APP_DATA / ".license")
    uniq = []
    for p in paths:
        if p not in uniq:
            uniq.append(p)
    return uniq

def _license_state_key():
    """Ключ подписи локального состояния лицензии: привязан к машине, не хранится в коде."""
    return hashlib.sha256(("OrdersPanel-state|" + str(machine_id())).encode("utf-8")).hexdigest()

def _sign_state(data):
    raw = json.dumps({k: v for k, v in data.items() if k != "_sig"}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(_license_state_key().encode("utf-8"), raw, hashlib.sha256).hexdigest()

def _verify_state(data):
    if not isinstance(data, dict) or "_sig" not in data:
        return False
    try:
        return hmac.compare_digest(data["_sig"], _sign_state(data))
    except Exception:
        return False

def _read_external_states():
    states = []
    for p in _license_external_paths():
        try:
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
                if _verify_state(data):
                    states.append(data)
        except Exception:
            pass
    # реестр Windows
    if sys.platform == "win32":
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\OrdersPanel", 0, winreg.KEY_READ)
            val, _ = winreg.QueryValueEx(key, "license")
            winreg.CloseKey(key)
            data = json.loads(val)
            if _verify_state(data):
                states.append(data)
        except Exception:
            pass
    return states

def _write_external_states(data):
    payload = dict(data)
    payload["_sig"] = _sign_state(payload)
    for p in _license_external_paths():
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    if sys.platform == "win32":
        try:
            import winreg
            key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\OrdersPanel")
            winreg.SetValueEx(key, "license", 0, winreg.REG_SZ, json.dumps(payload, ensure_ascii=False))
            winreg.CloseKey(key)
        except Exception:
            pass

def _external_merged():
    states = _read_external_states()
    if not states:
        return None
    merged = {
        "trial_started_at": None,
        "trial_days": 14,
        "licensed_until": None,
        "license_key": None,
        "machine_id": None,
        "last_seen": None,
    }
    starts = [s.get("trial_started_at") for s in states if s.get("trial_started_at")]
    if starts:
        merged["trial_started_at"] = min(starts)
    merged["trial_days"] = max(int(s.get("trial_days") or 0) for s in states) or 14
    lus = [s.get("licensed_until") for s in states if s.get("licensed_until")]
    if lus:
        merged["licensed_until"] = max(lus)
    for s in states:
        if s.get("license_key") and not merged["license_key"]:
            merged["license_key"] = s["license_key"]
        if s.get("machine_id") and not merged["machine_id"]:
            merged["machine_id"] = s["machine_id"]
    lasts = [s.get("last_seen") for s in states if s.get("last_seen")]
    if lasts:
        merged["last_seen"] = max(lasts)
    return merged

def _sync_license_state(row):
    try:
        data = {
            "trial_started_at": row["trial_started_at"],
            "trial_days": int(row["trial_days"] or 0),
            "licensed_until": row["licensed_until"],
            "license_key": row["license_key"],
            "machine_id": row["machine_id"],
            "last_seen": row["last_seen"] or iso_now(),
        }
        _write_external_states(data)
    except Exception:
        pass

def _license_row():
    try:
        r = db().execute("SELECT * FROM license_state WHERE id=1").fetchone()
    except Exception:
        return None
    ext = _external_merged()
    # восстановление из внешних источников, если БД пуста
    if r is None and ext is not None:
        try:
            mid = ext.get("machine_id") or machine_id()
            db().execute(
                "INSERT INTO license_state(id, trial_started_at, trial_days, licensed_until, license_key, machine_id, last_seen) VALUES(1,?,?,?,?,?,?)",
                (ext.get("trial_started_at") or iso_now(), ext.get("trial_days") or 14,
                 ext.get("licensed_until"), ext.get("license_key"), mid,
                 ext.get("last_seen") or iso_now()))
            db().commit()
            r = db().execute("SELECT * FROM license_state WHERE id=1").fetchone()
        except Exception:
            pass
    if r is None:
        try:
            mid = machine_id()
            db().execute("INSERT INTO license_state(id, trial_started_at, trial_days, machine_id, last_seen) VALUES(1,?,?,?,?)",
                         (iso_now(), 14, mid, iso_now()))
            db().commit()
            r = db().execute("SELECT * FROM license_state WHERE id=1").fetchone()
        except Exception:
            return None
    # синхронизация внешних из БД
    try:
        _sync_license_state(r)
    except Exception:
        pass
    # если внешние источники имеют более поздний срок лицензии — обновляем БД
    if ext is not None:
        try:
            db_lu = _parse_iso(r["licensed_until"])
            ext_lu = _parse_iso(ext.get("licensed_until"))
            if ext_lu is not None and (db_lu is None or ext_lu > db_lu):
                db().execute(
                    "UPDATE license_state SET licensed_until=?, license_key=COALESCE(?, license_key), trial_started_at=COALESCE(trial_started_at, ?), trial_days=? WHERE id=1",
                    (ext["licensed_until"], ext.get("license_key"), ext.get("trial_started_at"), ext.get("trial_days") or r["trial_days"]))
                db().commit()
                r = db().execute("SELECT * FROM license_state WHERE id=1").fetchone()
        except Exception:
            pass
    return r

def _owner_account():
    """Первый пользователь программы (id=1) — владелец. Подписка ему не нужна:
    владелец программы работает на любой машине без ключа."""
    try:
        u = getattr(g, "user", None)
        if not u:
            return False
        return int(u["id"]) == 1 and u["role"] in ("owner", "manager")
    except Exception:
        return False

_LICENSE_CACHE = {}                                 # результат проверки лицензии на несколько секунд
_LICENSE_CACHE_TTL = 5
_LICENSE_SEEN_AT = 0.0                              # когда последний раз писали last_seen
_LICENSE_SEEN_EVERY = 60                            # не чаще раза в минуту
_LICENSE_LOCK = threading.Lock()

def _license_cache_clear():
    _LICENSE_CACHE.clear()

def _license_touch_seen(r):
    """Обновляет last_seen в БД и внешних источниках, но не чаще раза в минуту."""
    global _LICENSE_SEEN_AT
    now_ts = time.time()
    with _LICENSE_LOCK:
        if now_ts - _LICENSE_SEEN_AT < _LICENSE_SEEN_EVERY:
            return
        _LICENSE_SEEN_AT = now_ts
    try:
        db().execute("UPDATE license_state SET last_seen=? WHERE id=1", (iso_now(),))
        db().commit()
    except Exception:
        pass
    try:
        ext = _external_merged() or {}
        ext.setdefault("trial_started_at", r["trial_started_at"])
        ext.setdefault("trial_days", r["trial_days"])
        ext.setdefault("licensed_until", r["licensed_until"])
        ext.setdefault("license_key", r["license_key"])
        ext.setdefault("machine_id", r["machine_id"])
        ext["last_seen"] = iso_now()
        _write_external_states(ext)
    except Exception:
        pass

def _license_status_compute(r):
    now = datetime.now()
    last = _parse_iso(r["last_seen"])
    effective = now
    if last is not None and now < last - timedelta(days=1):
        effective = last
    _license_touch_seen(r)
    # привязка к машине
    mid = machine_id()
    if r["machine_id"] and r["machine_id"] != mid:
        return "expired", {"machine": r["machine_id"], "until": r["licensed_until"], "reason": "machine-mismatch"}
    # Срок подписки берём только из подписанного ключа OPS2, а не из поля БД/файла:
    # подделать licensed_until без действующего ключа нельзя.
    if r["licensed_until"]:
        ok_key, payload = verify_license_key(r["license_key"] or "", mid)
        if ok_key:
            exp = str(payload.get("expiry") or "")
            lu = _parse_iso(exp)
            if lu is not None and effective <= lu:
                return "licensed", {"until": exp, "machine": r["machine_id"]}
    ts = _parse_iso(r["trial_started_at"])
    days = int(r["trial_days"] or 0)
    if ts is not None and days > 0 and effective <= ts + timedelta(days=days):
        left = (ts + timedelta(days=days) - effective).days
        return "trial", {"started": r["trial_started_at"], "days": days,
                        "left": max(0, left), "machine": r["machine_id"]}
    return "expired", {"machine": r["machine_id"], "until": r["licensed_until"]}

def license_status():
    """Возвращает (state, info): state in {licensed, trial, expired}; info dict."""
    if os.environ.get("LICENSE_DISABLED") == "1":
        return "licensed", {"reason": "disabled"}
    if _owner_account():
        return "licensed", {"reason": "owner", "until": "бессрочно"}
    r = _license_row()
    if r is None:
        return "licensed", {"reason": "no-row"}
    key = (str(STORAGE_ROOT), r["trial_started_at"], r["trial_days"],
           r["licensed_until"], r["machine_id"], r["last_seen"])
    now_ts = time.time()
    hit = _LICENSE_CACHE.get(key)
    if hit and hit[0] > now_ts:
        return hit[1], dict(hit[2])
    st, info = _license_status_compute(r)
    _LICENSE_CACHE[key] = (now_ts + _LICENSE_CACHE_TTL, st, dict(info))
    return st, info

def generate_license_key(machine, days, secret=None):
    """Генерация ключей перенесена в keygen/keygen.py (только у вендора)."""
    raise RuntimeError("Генерация ключей выполняется инструментом keygen/keygen.py на ПК вендора")

def verify_license_key(key, machine=None):
    """Проверяет ключ OPS2. Возвращает (ok, payload_or_error)."""
    key = (key or "").strip()
    if not key.startswith("OPS2-"):
        return False, "Неверный формат ключа (ожидается OPS2)"
    parts = key[5:].split(".")
    if len(parts) != 2:
        return False, "Неверный формат ключа"
    try:
        raw = _b64url_dec(parts[0])
        sig = _b64url_dec(parts[1])
    except Exception:
        return False, "Ключ повреждён"
    if not _CRYPTO_OK:
        return False, "Библиотека cryptography недоступна"
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(LICENSE_PUBLIC_KEY_B64))
        pub.verify(sig, raw)
    except Exception:
        return False, "Подпись ключа не совпадает"
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return False, "Ключ повреждён"
    if payload.get("v") != 2:
        return False, "Неподдерживаемая версия ключа"
    if machine is not None and payload.get("machine") != machine:
        return False, "Ключ выдан для другой машины"
    try:
        exp = datetime.fromisoformat(payload["expiry"]).date()
    except Exception:
        return False, "Неверная дата в ключе"
    if exp < date.today():
        return False, "Срок ключа уже истёк"
    return True, payload

def _meta_canon(meta):
    """Канонический вид version.json без поля sig — его и подписываем."""
    data = {k: v for k, v in (meta or {}).items() if k != "sig"}
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")

def verify_update_meta(meta):
    """Проверяет обязательную подпись version.json. Без подписи обновление не принимается."""
    sig = (meta or {}).get("sig")
    if not sig:
        raise ValueError("в version.json нет подписи — обновление не принимается")
    if not _CRYPTO_OK:
        raise ValueError("нет библиотеки cryptography для проверки подписи обновления")
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(UPDATE_PUBLIC_KEY_B64))
        pub.verify(_b64url_dec(str(sig)), _meta_canon(meta))
    except Exception:
        raise ValueError("подпись version.json не совпадает")
    return True

def activate_license(key):
    ok, res = verify_license_key(key, machine_id())
    if not ok:
        return False, res
    try:
        _license_row()
        db().execute("UPDATE license_state SET licensed_until=?, license_key=?, machine_id=? WHERE id=1",
                     (res["expiry"], key, machine_id()))
        db().commit()
        r = db().execute("SELECT * FROM license_state WHERE id=1").fetchone()
        if r is not None:
            _sync_license_state(r)
        _license_cache_clear()
    except Exception as e:
        return False, f"Не удалось сохранить: {e}"
    return True, res

from functools import wraps as _wraps

def owner_only(f):
    @_wraps(f)
    def w(*a, **k):
        if getattr(g, "user", None) is None or g.user["role"] != "owner":
            abort(403)
        return f(*a, **k)
    return w


def _owner_key_paths():
    """Где искать приватный ключ владельца."""
    cands = []
    try:
        cands.append(DATA_ROOT / "owner_private.pem")
    except Exception:
        pass
    try:
        cands.append(Path(__file__).resolve().parent / "keygen" / "keys" / "private.pem")
    except Exception:
        pass
    try:
        cands.append(BASE / "owner_private.pem")
    except Exception:
        pass
    return [p for p in cands if p is not None]


def _load_owner_private_key(password):
    from cryptography.hazmat.primitives import serialization
    for p in _owner_key_paths():
        try:
            if p.is_file():
                data = p.read_bytes()
                return serialization.load_pem_private_key(data, password=password.encode("utf-8")), p
        except Exception:
            continue
    return None, None


def _b64url_local(b):
    import base64
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def owner_log_add(action, machine="", days=None, expiry="", key="", note=""):
    """Пишет действие владельца. Ошибка журнала не должна ломать действие."""
    try:
        u = getattr(g, "user", None)
        who = (u["username"] if u is not None else "") or ""
        kh = hashlib.sha256((key or "").encode("utf-8")).hexdigest()[:12] if key else ""
        db().execute("INSERT INTO owner_log(at, who, action, machine, days, expiry, key_hash, note) VALUES(?,?,?,?,?,?,?,?)",
                     (iso_now(), who, action, machine or "", days, expiry or "", kh, note or ""))
        db().commit()
    except Exception:
        pass


@app.route("/owner")
@owner_only
def owner_page():
    key_path = None
    for p in _owner_key_paths():
        if p.is_file():
            key_path = str(p); break
    readonly = load_settings().get("READ_ONLY") == "1"
    try:
        log_rows = db().execute("SELECT * FROM owner_log ORDER BY id DESC LIMIT 20").fetchall()
    except Exception:
        log_rows = []
    key_info = session.pop("owner_key", None)
    verify_info = session.pop("owner_verify", None)
    return render("owner", key_path=key_path, readonly=readonly, log_rows=log_rows,
                  key_info=key_info, verify_info=verify_info)


@app.route("/owner/keyfile", methods=["POST"])
@owner_only
def owner_keyfile():
    f = request.files.get("keyfile")
    pw = request.form.get("password", "")
    if not f:
        flash("Файл не выбран")
        return redirect(url_for("owner_page"))
    data = f.read()
    # проверяем, что ключ открывается
    from cryptography.hazmat.primitives import serialization
    try:
        serialization.load_pem_private_key(data, password=pw.encode("utf-8"))
    except Exception as e:
        flash(f"Не удалось открыть ключ: {e}")
        return redirect(url_for("owner_page"))
    try:
        (DATA_ROOT / "owner_private.pem").write_bytes(data)
        owner_log_add("keyfile", note="сохранён приватный ключ")
        flash("Приватный ключ сохранён")
    except Exception as e:
        flash(f"Ошибка сохранения: {e}")
    return redirect(url_for("owner_page"))


@app.route("/owner/keygen", methods=["POST"])
@owner_only
def owner_keygen():
    machine = (request.form.get("machine") or "").strip()
    try:
        days = int(request.form.get("days") or 365)
    except ValueError:
        flash("Неверный срок")
        return redirect(url_for("owner_page"))
    password = request.form.get("password") or ""
    if not machine:
        flash("Укажите machine id")
        return redirect(url_for("owner_page"))
    priv, path = _load_owner_private_key(password)
    if priv is None:
        flash("Приватный ключ не найден или неверный пароль")
        return redirect(url_for("owner_page"))
    import json
    from datetime import datetime, timedelta
    now = datetime.now()
    expiry = (now + timedelta(days=days)).date().isoformat()
    payload = {"v": 2, "expiry": expiry, "machine": machine, "issued": now.isoformat(timespec="seconds"), "days": days}
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = priv.sign(raw)
    key = "OPS2-" + _b64url_local(raw) + "." + _b64url_local(sig)
    owner_log_add("keygen", machine=machine, days=days, expiry=expiry, key=key)
    session["owner_key"] = {"key": key, "expiry": expiry, "machine": machine}
    flash("Ключ сгенерирован. Срок до %s" % expiry)
    return redirect(url_for("owner_page"))


@app.route("/owner/readonly", methods=["POST"])
@owner_only
def owner_readonly():
    st = load_settings()
    on = request.form.get("on") == "1"
    st["READ_ONLY"] = "1" if on else "0"
    try:
        save_settings(st)
        owner_log_add("readonly", note="включён" if on else "выключен")
        flash("Режим только чтения включён" if on else "Режим только чтения выключен")
    except OSError as e:
        flash(f"Не удалось сохранить: {e}")
    return redirect(url_for("owner_page"))


@app.route("/owner/verify", methods=["POST"])
@owner_only
def owner_verify():
    key = (request.form.get("key") or "").strip()
    machine = (request.form.get("machine") or "").strip() or None
    mid = machine or machine_id()
    ok, res = verify_license_key(key, mid)
    owner_log_add("verify", machine=mid, note=("валиден" if ok else str(res)))
    if ok:
        note = "Ключ валиден. Срок до %s, машина %s" % (res.get("expiry"), res.get("machine"))
    else:
        note = "Ключ не валиден: %s" % res
    session["owner_verify"] = {"ok": ok, "text": note}
    flash(note)
    return redirect(url_for("owner_page"))


def is_superadmin():
    u = getattr(g, "user", None)
    if not u: return False
    # главный администратор — первый пользователь (id=1) с ролью manager
    try:
        if int(u["id"]) == 1 and u["role"] in ("manager", "owner"):
            return True
    except Exception:
        pass
    return False

def init_db():
    with closing(_connect(DB_PATH)) as c, c:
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
        CREATE TABLE IF NOT EXISTS order_template_tasks(
            id INTEGER PRIMARY KEY AUTOINCREMENT, template_id INTEGER NOT NULL,
            title TEXT NOT NULL, description TEXT, priority INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS order_template_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT, template_id INTEGER NOT NULL,
            name TEXT NOT NULL, qty REAL DEFAULT 1, price REAL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS idx_tpl_tasks ON order_template_tasks(template_id);
        CREATE INDEX IF NOT EXISTS idx_tpl_items ON order_template_items(template_id);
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
        CREATE TABLE IF NOT EXISTS order_costs(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
            title TEXT NOT NULL, amount REAL NOT NULL DEFAULT 0, created TEXT, who TEXT);
        CREATE TABLE IF NOT EXISTS saved_filters(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            name TEXT NOT NULL, query TEXT NOT NULL, created TEXT);
        CREATE TABLE IF NOT EXISTS login_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, username TEXT,
            ip TEXT, ok INTEGER DEFAULT 0, note TEXT);
        CREATE TABLE IF NOT EXISTS client_outbox(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, client_id INTEGER,
            channel TEXT, event TEXT, status TEXT, error TEXT, created TEXT, who TEXT,
            subject TEXT, body TEXT);
        CREATE INDEX IF NOT EXISTS idx_orders_due ON orders(deadline);
        CREATE INDEX IF NOT EXISTS idx_files_order ON files(order_id, kind);
        CREATE INDEX IF NOT EXISTS idx_versions_file ON file_versions(file_id);
        CREATE INDEX IF NOT EXISTS idx_tasks_order ON tasks(order_id, status);
        CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(due, status);
        CREATE INDEX IF NOT EXISTS idx_payments_order ON payments(order_id);
        CREATE INDEX IF NOT EXISTS idx_messages_order ON messages(order_id);
        CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit(entity, entity_id);
        CREATE INDEX IF NOT EXISTS idx_audit_at ON audit(at);
        CREATE INDEX IF NOT EXISTS idx_outbox_order ON client_outbox(order_id);
        CREATE TABLE IF NOT EXISTS schema_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, from_v INTEGER, to_v INTEGER,
            app_version TEXT, note TEXT);
        CREATE TABLE IF NOT EXISTS login_fails(ip TEXT, at TEXT, username TEXT);
        CREATE INDEX IF NOT EXISTS idx_login_fails ON login_fails(ip, at);
        CREATE TABLE IF NOT EXISTS rate_events(kind TEXT, ip TEXT, at TEXT);
        CREATE INDEX IF NOT EXISTS idx_rate_events ON rate_events(kind, ip, at);
        CREATE TABLE IF NOT EXISTS license_state(
            id INTEGER PRIMARY KEY CHECK(id=1),
            trial_started_at TEXT,
            trial_days INTEGER DEFAULT 14,
            licensed_until TEXT,
            license_key TEXT,
            machine_id TEXT,
            last_seen TEXT,
            admin_secret TEXT);
        CREATE TABLE IF NOT EXISTS owner_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, who TEXT, action TEXT,
            machine TEXT, days INTEGER, expiry TEXT, key_hash TEXT, note TEXT);

        CREATE TABLE IF NOT EXISTS ui_prefs(
            user_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, updated TEXT,
            PRIMARY KEY(user_id, key));
        CREATE TABLE IF NOT EXISTS pay_links(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, token TEXT UNIQUE,
            amount REAL, created TEXT, reported TEXT, note TEXT, who TEXT);
        CREATE INDEX IF NOT EXISTS idx_pay_links_order ON pay_links(order_id);
        """)
        try:
            c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS orders_fts USING fts5(title, body, tokenize='unicode61')")
        except sqlite3.Error:
            pass                                        # в редких сборках SQLite нет FTS5 — поиск работает через LIKE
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
        for col, typ in (("quote_no", "TEXT"), ("quote_status", "TEXT DEFAULT 'Черновик'"),
                         ("quote_sent", "TEXT"), ("quote_kind", "TEXT DEFAULT 'КП'"),
                         ("quote_discount", "REAL DEFAULT 0"), ("repeat_days", "INTEGER DEFAULT 0"),
                         ("series_id", "INTEGER")):
            if col not in [r[1] for r in c.execute("PRAGMA table_info(orders)")]:
                c.execute(f"ALTER TABLE orders ADD COLUMN {col} {typ}")
        if "totp_secret" not in [r[1] for r in c.execute("PRAGMA table_info(users)")]:
            c.execute("ALTER TABLE users ADD COLUMN totp_secret TEXT")
        if "totp_enabled" not in [r[1] for r in c.execute("PRAGMA table_info(users)")]:
            c.execute("ALTER TABLE users ADD COLUMN totp_enabled INTEGER DEFAULT 0")
        # индексы по колонкам, которые появляются выше через ALTER (на новой базе их ещё нет)
        for stmt in ("CREATE INDEX IF NOT EXISTS idx_orders_arch ON orders(archived, status)",
                     "CREATE INDEX IF NOT EXISTS idx_orders_client ON orders(client_id)",
                     "CREATE INDEX IF NOT EXISTS idx_orders_assignee ON orders(assignee_id)",
                     "CREATE INDEX IF NOT EXISTS idx_clients_regular ON clients(regular)"):
            try: c.execute(stmt)
            except sqlite3.Error: pass
        if not c.execute("SELECT COUNT(*) FROM services").fetchone()[0]:
            for nm, pr, un in (("Дизайн макета", 0, "шт"), ("Вёрстка", 0, "шт"), ("Печать", 0, "шт"), ("Доработка", 0, "час")):
                c.execute("INSERT INTO services(name,price,unit) VALUES(?,?,?)", (nm, pr, un))
        # --- 3.11: поля для периода, документов, оплаты, сессий и бота ---
        for table, col, typ in (("orders", "created_iso", "TEXT"), ("orders", "completed_at", "TEXT"),
                                ("orders", "act_no", "TEXT"), ("orders", "pay_token", "TEXT"),
                                ("orders", "pay_token_at", "TEXT"),
                                ("users", "session_epoch", "INTEGER DEFAULT 0"),
                                ("users", "telegram_chat_id", "TEXT")):
            if col not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        # старые ссылки оплаты без даты создания получают дату один раз — срок считается с обновления
        c.execute("UPDATE orders SET pay_token_at=? WHERE pay_token IS NOT NULL AND pay_token<>'' "
                  "AND (pay_token_at IS NULL OR pay_token_at='')", (iso_now(),))
        for table, col, typ in (("client_outbox", "replied", "INTEGER DEFAULT 0"),
                                ("client_outbox", "replied_at", "TEXT"),
                                ("users", "permissions", "TEXT")):
            if col not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        for oid, created, upd in c.execute("SELECT id, created, updated_at FROM orders WHERE created_iso IS NULL").fetchall():
            iso = ""
            for fmt in ("%d.%m.%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                try:
                    iso = datetime.strptime(created or "", fmt).strftime("%Y-%m-%d %H:%M:%S"); break
                except (TypeError, ValueError): pass
            c.execute("UPDATE orders SET created_iso=? WHERE id=?", (iso or (upd or iso_now()), oid))
        for oid, at in c.execute("SELECT entity_id, MAX(at) FROM audit WHERE entity='order' AND action='status' "
                                 "AND new_value='Выполнен' GROUP BY entity_id").fetchall():
            c.execute("UPDATE orders SET completed_at=? WHERE id=? AND completed_at IS NULL", (at, oid))
        c.execute("UPDATE agent_runs SET status='error', error='Прервано перезапуском программы' WHERE status IN ('queued','running')")
        c.execute("UPDATE agent_samples SET status='error', error='Изучение прервано перезапуском программы' WHERE status='studying'")
        # версия схемы и журнал миграций (п.14)
        cur_v = c.execute("PRAGMA user_version").fetchone()[0]
        if cur_v < SCHEMA_VERSION:
            c.execute(f"PRAGMA user_version={int(SCHEMA_VERSION)}")
            c.execute("INSERT INTO schema_log(at, from_v, to_v, app_version, note) VALUES(?,?,?,?,?)",
                      (iso_now(), cur_v, SCHEMA_VERSION, APP_VERSION, MIGRATIONS.get(SCHEMA_VERSION, "")))

BACKUP_DIR = STORAGE_ROOT / "backups"
UPDATE_DIR = STORAGE_ROOT / "updates"
BACKUP_DIR.mkdir(parents=True, exist_ok=True)

def _db_snapshot(dest):
    """Консистентная копия базы: учитывает WAL, в отличие от простого копирования файла."""
    try:
        src = sqlite3.connect(DB_PATH, timeout=DB_TIMEOUT)
        try:
            dst = sqlite3.connect(dest)
            try: src.backup(dst)
            finally: dst.close()
        finally: src.close()
    except sqlite3.Error:
        shutil.copy2(DB_PATH, dest)

def make_backup(tag="auto"):
    """Снимок БД и файлов хранилища. Возвращает путь к zip или None."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    d = BACKUP_DIR / f"{ts}_{tag}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        if DB_PATH.exists(): _db_snapshot(d / "orders.db")
        if KEY_PATH.exists(): shutil.copy2(KEY_PATH, d / "secret.key")
        if SETTINGS.exists(): shutil.copy2(SETTINGS, d / "settings.json")
        zip_path = BACKUP_DIR / f"{ts}_{tag}.zip"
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
        except NameError: pass
        return None
    # ротация: храним последние 10 снимков
    zips = sorted(BACKUP_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in zips[10:]:
        old.unlink(missing_ok=True)
        folder = BACKUP_DIR / old.stem
        if folder.exists(): shutil.rmtree(folder, ignore_errors=True)
    try: offsite_copy(zip_path)                 # копия в облачную/внешнюю папку, если задана
    except Exception: pass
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
            snap = make_backup("scheduled")
            with app.app_context():
                if not snap:
                    push("⚠ Автоматический снимок базы не создался — проверьте папку снимков и диск")
                last = kv_get("backup_verified", "")
                if not last or (datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).days >= 7:
                    zips = sorted(BACKUP_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
                    if zips:
                        ok, msg = verify_backup(zips[0])
                        kv_set("backup_verified", iso_now())
                        if not ok: push(f"⚠ Последний снимок повреждён: {zips[0].name} ({msg})")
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
    """Возвращает (новая_версия, путь_к_новому_exe) или None.
    Локальное обновление проверяется так же строго, как из сети: нужны version.json и контрольная сумма."""
    try:
        UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    vf = UPDATE_DIR / "version.json"
    if not vf.exists():
        return None
    meta = load_meta(vf)
    new_ver = str(meta.get("version") or "")
    if _parse_version(new_ver) <= _parse_version(APP_VERSION):
        return None
    candidates = list(UPDATE_DIR.glob("*.exe"))
    if not candidates:
        return None
    preferred = str(meta.get("exe") or meta.get("setup") or "")
    chosen = None
    if preferred:
        for c in candidates:
            if c.name == preferred: chosen = c; break
    if chosen is None:
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        chosen = candidates[0]
    check_update_file(chosen, meta)
    return new_ver, chosen


def apply_update(new_exe):
    """Создаёт updater-батник, запускает его и завершает приложение.
    Портативный режим (папка программы доступна для записи) обновляет напрямую;
    установленный режим (Program Files) запрашивает права администратора через UAC."""
    import subprocess, tempfile
    snap = make_backup("before-update")
    if not snap:
        raise RuntimeError("не удалось создать снимок базы перед обновлением")
    target = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    new_exe = Path(new_exe).resolve()
    # Без version.json и совпавшей контрольной суммы обновление не ставим.
    check_update_file(new_exe)
    # Доступность папки проверяем пробным файлом — os.access на Windows ненадёжен.
    writable = False
    try:
        probe = target.parent / ".orderspanel_write_test"
        probe.write_text("x", encoding="utf-8")
        probe.unlink(missing_ok=True)
        writable = True
    except OSError:
        writable = False
    if writable:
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
    else:
        ps = (f'Start-Sleep -Seconds 2; '
              f'Copy-Item -LiteralPath "{new_exe}" -Destination "{target}" -Force; '
              f'Start-Process -FilePath "{target}"')
        subprocess.Popen(
            ["powershell", "-NoProfile", "-Command",
             f'Start-Process powershell -ArgumentList \'-NoProfile -Command "{ps}"\' -Verb RunAs'],
            creationflags=0x00000008,
        )
    os._exit(0)


# ---------- доступ ----------
@app.before_request
def load_user():
    g.user = None
    if "_csrf" not in session: session["_csrf"] = secrets.token_urlsafe(24)
    if request.endpoint in ("static", "pwa_manifest", "pwa_sw", "pwa_icon", "pwa_offline"): return
    if (request.path.startswith("/s/") or request.path.startswith("/brief")
            or request.path.startswith("/c/") or request.path.startswith("/intake/")
            or request.path.startswith("/pay/")): return
    if db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        if request.endpoint not in ("setup", "login_storage"): return redirect(url_for("setup"))
        return
    uid = session.get("uid")
    if uid: g.user = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    try: epoch = int(session.get("epoch", 0))
    except (TypeError, ValueError): epoch = -1          # испорченное значение в cookie — сессию считаем старой
    if g.user and epoch != int(g.user["session_epoch"] or 0):
        session.clear(); g.user = None                  # пароль сменили или «вышли на всех устройствах»
    if not g.user and request.endpoint not in ("login", "setup", "login_storage"):
        return redirect(url_for("login"))
    # проверка подписки/лицензии (в тестах отключена)
    if not app.config.get("TESTING") and request.endpoint not in LICENSE_WHITELIST \
       and not (request.path.startswith("/s/") or request.path.startswith("/brief")
                or request.path.startswith("/c/") or request.path.startswith("/intake/")
                or request.path.startswith("/pay/")):
        st, _ = license_status()
        if st == "expired":
            return redirect(url_for("activate"))

def manager_only(f):
    @wraps(f)
    def w(*a, **k):
        if g.user["role"] not in ("manager", "owner"): abort(403)
        return f(*a, **k)
    return w

def is_mgr(): return bool(g.user) and g.user["role"] in ("manager", "owner")

def is_owner(): return bool(g.user) and g.user["role"] == "owner"

PERM_LIST = (("money", "Суммы, маржа, документы и отчёты"),
             ("delete", "Удаление заказов, клиентов и файлов"),
             ("settings", "Настройки, сотрудники, снимки, обновление"),
             ("export", "Выгрузка и экспорт"))

def has_perm(p):
    """Права менеджера. Пустой список = все права (как раньше)."""
    u = getattr(g, "user", None)
    if not u: return False
    if u["role"] == "viewer": return False
    if u["role"] == "owner": return True
    raw = u["permissions"] if "permissions" in u.keys() else None
    if raw is None or str(raw).strip() == "":
        return u["role"] == "manager"
    return p in [x.strip() for x in str(raw).split(",") if x.strip()]

def perm_checked(u, key):
    raw = u["permissions"] if "permissions" in u.keys() else None
    if u["role"] == "owner": return True
    if raw is None or str(raw).strip() == "": return u["role"] == "manager"
    return key in [x.strip() for x in str(raw).split(",")]

app.jinja_env.globals["has_perm"] = has_perm
app.jinja_env.globals["perm_checked"] = perm_checked
app.jinja_env.globals["PERM_LIST"] = PERM_LIST

@app.before_request
def perm_guard():
    """Закрывает разделы, если у менеджера убрано право."""
    if not getattr(g, "user", None) or app.config.get("TESTING"): return
    ep = request.endpoint or ""
    if ep in ("delete_order", "client_delete", "cost_delete", "file_delete", "section_delete") and not has_perm("delete"):
        abort(403)
    if ep.startswith("export") or ep == "portable_zip" or ep == "import_page":
        if not has_perm("export"): abort(403)
    if ep.startswith(("settings_", "backups_", "update_")) or ep in ("users", "user_add", "user_password", "user_delete", "user_perms", "security_page", "diagnostics_page"):
        if not has_perm("settings"): abort(403)
    if ep in ("dashboard", "reports_page", "documents_page") and not has_perm("money"):
        abort(403)

@app.before_request
def readonly_guard():
    """Режим только чтения блокирует изменения для всех, кроме выключения режима и входа."""
    if request.method != "POST":
        return
    if load_settings().get("READ_ONLY") != "1":
        return
    if request.endpoint in ("owner_readonly", "login", "logout", "activate"):
        return
    abort(403)

def can_view_all(): return bool(g.user) and g.user["role"] in ("manager", "viewer", "owner")

@app.before_request
def viewer_readonly():
    """Наблюдатель видит данные, но ничего не меняет."""
    u = getattr(g, "user", None)
    if request.method == "POST" and u and u["role"] == "viewer":
        abort(403)

def get_order(oid):
    o = db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone() or abort(404)
    me = getattr(g, "user", None)
    if me and not can_view_all() and o["assignee_id"] != me["id"]: abort(403)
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
    text = request.form.get("text", "").strip()[:4000]
    if text:
        db().execute("INSERT INTO messages(order_id,author_type,author_name,text,created) VALUES(?,?,?,?,?)",
            (oid, "manager", (g.user["full_name"] or g.user["username"]), text, datetime.now().strftime("%d.%m.%Y %H:%M")))
        db().commit(); touch(oid)
        push(f"💬 Заказ №{oid}: {g.user['full_name'] or g.user['username']} — {text[:300]}")
    return redirect(url_for("order", oid=oid) + "#chat")


@app.route("/s/<token>/message", methods=["POST"])
def client_message(token):
    o = client_order_or_404(token)
    if not rate_limit("client_msg", 20, 600):
        return simple_page("Сообщение", "<p>Слишком много сообщений. Попробуйте через несколько минут.</p>"), 429
    text = request.form.get("text", "").strip()[:2000]
    if text:
        db().execute("INSERT INTO messages(order_id,author_type,author_name,text,created) VALUES(?,?,?,?,?)",
            (o["id"], "client", o["client"] or "Клиент", text, datetime.now().strftime("%d.%m.%Y %H:%M")))
        db().commit(); touch(o["id"]); mark_client_replied(o["id"])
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
    paid_map = {r["order_id"]: float(r["s"] or 0) for r in
                db().execute("SELECT order_id, SUM(amount) s FROM payments GROUP BY order_id").fetchall()}
    total_paid = sum(paid_map.get(o["id"], 0) for o in allo)
    # нагрузка исполнителей и просроченные заказы
    users_dash = db().execute("SELECT id, full_name, role FROM users ORDER BY full_name").fetchall()
    wl = {u["id"]: {"name": u["full_name"], "active": 0, "late": 0, "tasks": 0} for u in users_dash}
    late_orders = []
    for o in allo:
        if o["assignee_id"] in wl:
            wl[o["assignee_id"]]["active"] += 1
        if o["deadline"]:
            try: dl = _dt.date.fromisoformat(o["deadline"])
            except ValueError: dl = None
            if dl and dl < today and o["status"] not in ("Выполнен", "Отменён"):
                if o["assignee_id"] in wl: wl[o["assignee_id"]]["late"] += 1
                late_orders.append((dl, o))
    for r in db().execute("SELECT assignee_id, COUNT(*) n FROM tasks WHERE status NOT IN ('Выполнена','Отменена') "
                          "AND assignee_id IS NOT NULL GROUP BY assignee_id").fetchall():
        if r["assignee_id"] in wl: wl[r["assignee_id"]]["tasks"] = r["n"]
    late_orders.sort(key=lambda x: x[0])
    # состояние системы: снимки базы и место на диске
    health_problems = []
    zips = sorted(BACKUP_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    last_bk = datetime.fromtimestamp(zips[0].stat().st_mtime) if zips else None
    if not last_bk:
        health_problems.append("ещё не сделано ни одного снимка базы")
    elif (datetime.now() - last_bk).total_seconds() > 48 * 3600:
        health_problems.append(f"последний снимок базы {fmt_date(last_bk.isoformat())} — старше 2 суток")
    try: free_bytes = shutil.disk_usage(STORAGE_ROOT).free
    except OSError: free_bytes = None
    if free_bytes is not None and free_bytes < 1024 ** 3:
        health_problems.append("на диске меньше 1 ГБ свободного места")
    try: lost_n = len(lost_files())
    except Exception: lost_n = 0
    if lost_n:
        health_problems.append(f"записей о файлах без файла на диске: {lost_n}")
    health_html = ("<div class='box'><h2>Состояние системы</h2>"
                   + ("<div class='alert late'>" + "<br>".join(_html.escape(x) for x in health_problems) + "</div>" if health_problems else
                      "<p class='mute' style='margin:0'>Снимки базы свежие, место на диске есть.</p>")
                   + "<p class='mute' style='margin:8px 0 0'>Последний снимок: "
                   + (fmt_date(last_bk.isoformat()) if last_bk else "нет")
                   + (f" · свободно на диске: {human(free_bytes)}" if free_bytes is not None else "")
                   + f" · <a href='{url_for('diagnostics_page')}'>Диагностика</a></p></div>")
    body = health_html + "<div class='kpi'>"
    for s, c in status_counts.items():
        body += f"<div><span>{_html.escape(s)}</span><b>{c}</b></div>"
    body += (f"<div><span>Всего активных</span><b>{len(allo)}</b></div>"
             f"<div><span>Просроченные</span><b>{late}</b></div>"
             f"<div><span>Сумма активных</span><b>{money(total_amount)}</b></div>"
             f"<div><span>Оплачено</span><b>{money(total_paid)}</b></div>"
             f"<div><span>Долг</span><b>{money(total_amount - total_paid)}</b></div>"
             "</div>")
    body += ("<div class='grid'><div class='box'><h2>Нагрузка исполнителей</h2>"
             "<table><tr><th>Сотрудник</th><th>Активных заказов</th><th>Просрочено</th><th>Открытых задач</th></tr>")
    for _uid, w in wl.items():
        body += (f"<tr><td>{_html.escape(w['name'] or '—')}</td><td>{w['active']}</td>"
                 f"<td style='color:{'var(--warn)' if w['late'] else 'inherit'}'>{w['late']}</td><td>{w['tasks']}</td></tr>")
    body += "</table></div><div class='box'><h2>Просроченные заказы</h2>"
    if late_orders:
        body += "<table><tr><th>Заказ</th><th>Срок</th><th>Исполнитель</th><th>Статус</th></tr>"
        for dl, o in late_orders[:10]:
            an = (wl.get(o["assignee_id"]) or {}).get("name") or "—"
            body += (f"<tr><td><a href='{url_for('order', oid=o['id'])}'>№{o['id']} {_html.escape(o['title'])}</a></td>"
                     f"<td class='mute'>{fmt_date(o['deadline'])}</td><td>{_html.escape(an)}</td>"
                     f"<td>{_html.escape(o['status'] or '')}</td></tr>")
        body += "</table>"
        if len(late_orders) > 10:
            body += f"<p class='mute'>Показаны первые 10 из {len(late_orders)}.</p>"
    else:
        body += "<p class='mute' style='margin:0'>Просроченных заказов нет.</p>"
    body += "</div></div>"
    peak = max(day_counts.values()) or 1
    body += "<div class='box'><h2>Заказы по дням (30 дней)</h2><div class='bars'>"
    for d, c in day_counts.items():
        body += (f"<div class='barrow'><span>{d[8:]}.{d[5:7]}</span>"
                 f"<i style='width:{max(1.5, c / peak * 100):.1f}%'></i><b>{c}</b></div>")
    body += "</div></div>"
    body += ("<div class='grid'><div class='box'><h2>Топ клиентов</h2>"
             "<table><tr><th>Клиент</th><th>Заказов</th></tr>")
    for name, c in top_clients:
        body += f"<tr><td>{_html.escape(name)}</td><td>{c}</td></tr>"
    body += ("</table></div><div class='box'><h2>Быстрые ссылки</h2>"
             "<p><a href='/'>Все заказы</a></p><p><a href='/calendar'>Календарь сроков</a></p>"
             "<p><a href='/reports'>Отчёты</a></p><p><a href='/tasks'>Задачи</a></p></div></div>")
    return render("dashboard", dash_html=body)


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
                f"Срок: {fmt_date(o['deadline'] if o['deadline'] else '')}\nСоздан: {fmt_date(o['created'] if o['created'] else '')}\n"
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
<p class="mute">Клиент: {{ cl.name if cl else (o.client or '—') }} · Статус: <span class="st">{{ o.status }}</span> · Срок: {{ o.deadline|ru_date }}</p>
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

app.jinja_env.filters["human"] = human
app.jinja_env.filters["fmt_time"] = fmt_time

SECTIONS = {"index": "Заказы", "dashboard": "Дашборд", "tasks_page": "Задачи", "notifications_page": "Уведомления", "agent_page": "ИИ-агент", "portfolio_page": "Портфолио", "archive_page": "Архив", "clients": "Клиенты", "users": "Сотрудники", "settings_page": "Настройки",
            "settings_storage": "Настройки", "update_page": "Обновление", "update_check": "Обновление",
            "update_install": "Обновление", "update_upload": "Обновление", "update_local": "Обновление",
            "backups_page": "Снимки", "templates_page": "Шаблоны", "audit_page": "Журнал",
            "calendar_page": "Календарь", "reports_page": "Отчёты", "services_page": "Услуги и цены",
            "trash_page": "Корзина", "quote_page": "Коммерческое предложение", "compare_versions": "Сравнение версий",
            "share_log": "Журнал доступа", "brief_page": "Заявка", "client_portal": "Личный кабинет", "preflight_page": "Техконтроль",
            "documents_page": "Документы и долги", "workload_page": "Загрузка сотрудников", "search_page": "Поиск",
            "import_page": "Импорт и выгрузка", "pay_page": "Оплата",
            "owner_page": "Владелец", "owner_keyfile": "Владелец", "owner_keygen": "Владелец",
            "owner_readonly": "Владелец", "owner_verify": "Владелец", "settings_license_page": "Лицензии"}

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
    elif ep == "quote_page":
        name, parent = f"КП по заказу №{va.get('oid')}", ("Заказы", url_for("index"))
    elif ep == "settings_license_page": name, parent = "Лицензии", ("Настройки", url_for("settings_page"))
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
    kw.setdefault("ui_prefs", ui_prefs_get(g.user["id"]) if getattr(g, "user", None) else {})
    return render_template_string(PAGE, view=view, user=g.user, root=STORAGE_ROOT, **kw)

@app.route("/ui/prefs", methods=["POST"])
def ui_prefs_save():
    """Сохраняет состояние разделов текущего пользователя."""
    if not g.user: abort(403)
    data = request.get_json(silent=True) or {}
    items = data.get("items")
    if not isinstance(items, dict): return {"ok": False, "error": "нет данных"}, 400
    for key, value in list(items.items())[:100]:
        key = str(key)[:80]
        if not re.fullmatch(r"[A-Za-z0-9_\-:#.]{1,80}", key): continue
        ui_prefs_set(g.user["id"], key, "1" if str(value) in ("1", "true", "True") else "0")
    db().commit()
    return {"ok": True}

@app.route("/ui/prefs/reset", methods=["POST"])
def ui_prefs_reset():
    if not g.user: abort(403)
    db().execute("DELETE FROM ui_prefs WHERE user_id=?", (g.user["id"],)); db().commit()
    flash("Вид разделов сброшен")
    return redirect(request.referrer or url_for("index"))


# ---------- PWA: манифест, иконки, service worker ----------
_PWA_ICON_CACHE = {}
def _pwa_icon(size):
    if size in _PWA_ICON_CACHE: return _PWA_ICON_CACHE[size]
    ready = BASE / f"icon-{size}.png"          # готовая иконка, лежит рядом с программой
    if ready.exists():
        try:
            b = ready.read_bytes(); _PWA_ICON_CACHE[size] = b; return b
        except OSError:
            pass
    # запасной вариант: рисуем ту же иконку сами (тёмный корпус + неоновое кольцо)
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (size, size), "#232629")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=max(2, size // 5), fill="#2b3035")
    d.ellipse((size * .14, size * .14, size * .86, size * .86), outline="#2fa8ff",
              width=max(2, size // 26))
    try:
        from PIL import ImageFont
        f = ImageFont.load_default(size=int(size * .42))
        d.text((size / 2, size / 2), "З", fill="#ffffff", anchor="mm", font=f)
    except Exception:
        d.text((size / 2, size / 2), "З", fill="#ffffff", anchor="mm")
    import io
    buf = io.BytesIO(); img.save(buf, format="PNG"); b = buf.getvalue()
    _PWA_ICON_CACHE[size] = b; return b

@app.route("/manifest.webmanifest")
def pwa_manifest():
    from flask import jsonify
    return jsonify({
        "name": "Панель заказов", "short_name": "Заказы", "start_url": "/",
        "display": "standalone", "background_color": "#232629", "theme_color": "#2fa8ff",
        "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}],
    })

@app.route("/icon-<int:size>.png")
def pwa_icon(size):
    if size not in (192, 512): abort(404)
    from flask import Response
    return Response(_pwa_icon(size), mimetype="image/png")

@app.route("/offline")
def pwa_offline():
    return simple_page("Нет сети", "<p>Программа не может связаться с компьютером. Проверьте, что панель запущена и связь восстановилась.</p><p><a href='/'>Попробовать снова</a></p>")

@app.route("/sw.js")
def pwa_sw():
    from flask import Response
    js = """const CACHE='orders-v3';
self.addEventListener('install',function(e){e.waitUntil(caches.open(CACHE).then(function(c){return c.addAll(['/offline','/manifest.webmanifest','/icon-192.png','/icon-512.png']);}));self.skipWaiting();});
self.addEventListener('activate',function(e){e.waitUntil(caches.keys().then(function(ks){return Promise.all(ks.filter(function(k){return k!==CACHE;}).map(function(k){return caches.delete(k);}));}));self.clients.claim();});
self.addEventListener('fetch',function(e){var r=e.request;if(r.method!=='GET')return;
if(r.mode==='navigate'){e.respondWith(fetch(r).catch(function(){return caches.match('/offline');}));return;}  // страницы не кэшируем: иначе после обновления видна старая версия и старый токен формы
e.respondWith(fetch(r).then(function(res){if(res.ok&&r.url.indexOf(self.location.origin)===0){var c=res.clone();caches.open(CACHE).then(function(ca){ca.put(r,c);});}return res;}).catch(function(){return caches.match(r);}));});
"""
    return Response(js, mimetype="application/javascript")


# ---------- вход ----------
@app.route("/setup", methods=["GET", "POST"])
def setup():
    if db().execute("SELECT COUNT(*) FROM users").fetchone()[0]: return redirect(url_for("login"))
    if request.method == "POST":
        u, p = request.form["username"].strip(), request.form["password"]
        if not u or len(p) < 8: flash("Логин обязателен, пароль не короче 8 символов")
        else:
            db().execute("INSERT INTO users(username,full_name,password_hash,role) VALUES(?,?,?,'owner')",
                (u, request.form.get("full_name", "").strip() or u, generate_password_hash(p)))
            db().commit(); flash("Менеджер создан. Войдите.")
            return redirect(url_for("login"))
    return render("setup")

LOGIN_FAILS = {}                                     # резерв, если БД недоступна

def login_locked(ip):
    """Лимит неудачных входов хранится в БД: переживает перезапуск и общий для процессов."""
    since = (datetime.now() - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        db().execute("DELETE FROM login_fails WHERE at<?", ((datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"),))
        return db().execute("SELECT COUNT(*) FROM login_fails WHERE ip=? AND at>?", (ip, since)).fetchone()[0] >= 8
    except sqlite3.Error:
        t = time.time(); LOGIN_FAILS[ip] = [x for x in LOGIN_FAILS.get(ip, []) if t - x < 600]
        return len(LOGIN_FAILS[ip]) >= 8

def login_fail_add(ip, username):
    try:
        db().execute("INSERT INTO login_fails(ip,at,username) VALUES(?,?,?)", (ip, iso_now(), username)); db().commit()
    except sqlite3.Error:
        LOGIN_FAILS.setdefault(ip, []).append(time.time())

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ip = request.remote_addr
        username = (request.form.get("username") or "").strip()
        need = bool(db().execute("SELECT 1 FROM users WHERE username=? AND totp_enabled=1", (username,)).fetchone())
        if login_locked(ip):
            log_login(username, False, "блокировка после неудачных попыток")
            flash("Слишком много неверных попыток входа. Подождите 10 минут.")
            return render("login", need_totp=need, login_name=username)
        r = db().execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if r and check_password_hash(r["password_hash"], request.form.get("password") or ""):
            if r["totp_enabled"] and not totp_verify(r["totp_secret"], request.form.get("code")):
                log_login(username, False, "неверный код 2FA")
                flash("Введите шестизначный код из приложения-аутентификатора")
                return render("login", need_totp=True, login_name=username)
            LOGIN_FAILS.pop(ip, None)
            try:
                db().execute("DELETE FROM login_fails WHERE ip=?", (ip,)); db().commit()
            except sqlite3.Error: pass
            session.clear(); session.permanent = True; session["uid"] = r["id"]
            session["epoch"] = int(r["session_epoch"] or 0)
            log_login(username, True, "2FA" if r["totp_enabled"] else "")
            return redirect(url_for("index"))
        login_fail_add(ip, username)
        log_login(username, False, "неверный пароль")
        flash("Неверный логин или пароль")
        return render("login", need_totp=need, login_name=username)
    return render("login")

@app.route("/logout", methods=["POST"])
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
    _license_cache_clear()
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
    if not u or len(f["password"]) < 8 or f["role"] not in ROLES:
        flash("Логин обязателен, пароль не короче 8 символов")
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
    if len(p) < 8: flash("Пароль не короче 8 символов")
    else:
        db().execute("UPDATE users SET password_hash=?, session_epoch=COALESCE(session_epoch,0)+1 WHERE id=?",
                     (generate_password_hash(p), uid))
        db().commit()
        if uid == g.user["id"]:
            row = db().execute("SELECT session_epoch FROM users WHERE id=?", (uid,)).fetchone()
            session["epoch"] = int(row["session_epoch"] or 0)   # текущую сессию оставляем
        flash("Пароль изменён. Другие сессии этого сотрудника завершены")
        audit("password", "user", uid, note="смена пароля")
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

@app.route("/users/<int:uid>/perms", methods=["POST"])
@manager_only
def user_perms(uid):
    u = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(404)
    if u["role"] != "manager":
        flash("Права настраиваются только у менеджеров")
    else:
        chosen = [k for k, _ in PERM_LIST if request.form.get(k)]
        if uid == g.user["id"] and "settings" not in chosen:
            flash("Нельзя убрать у себя право «Настройки» — иначе вы потеряете доступ к этой странице")
            return redirect(url_for("users"))
        db().execute("UPDATE users SET permissions=? WHERE id=?", (",".join(chosen) or "none", uid)); db().commit()
        audit("perms", "user", uid, note=", ".join(chosen) or "нет прав")
        flash("Права сохранены")
    return redirect(url_for("users"))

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
UPDATE_TMP, UPDATE_BAT = DATA_ROOT / "update_tmp", DATA_ROOT / "update.bat"
IS_URL = lambda x: bool(re.match(r"https?://", x))

def update_source():
    """Источник обновлений: папка, version.json или адрес. Относительный путь — от папки программы."""
    src = (cfg("UPDATE_SOURCE", "") or "").strip()
    if src and not IS_URL(src) and not Path(src).is_absolute():
        src = str(BASE / src)
    return src

def update_meta_path():
    """Путь к version.json (или адрес) либо None, если источник не задан."""
    src = update_source()
    if not src: return None
    if IS_URL(src): return src
    try:
        return str(Path(src) / "version.json") if Path(src).is_dir() else src
    except OSError:
        return None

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
    verify_update_meta(m)
    return m

def update_key(p, meta=None):
    """Тип файла обновления: setup (установщик), exe (программа) или script (app.py)."""
    p = Path(p); meta = meta or {}
    if p.suffix.lower() != ".exe": return "script"
    if p.name.lower() == str(meta.get("setup") or "").lower(): return "setup"
    return "exe"

def check_update_file(p, meta=None):
    """Проверка файла обновления: контрольная сумма обязательна, версия строго новее текущей,
    а версия внутри app.py должна совпадать с version.json. Возвращает версию файла."""
    p = Path(p)
    meta = meta if meta is not None else load_meta(p)
    if not meta or not isinstance(meta, dict): raise ValueError("нет version.json - нечем проверить обновление")
    key = update_key(p, meta)
    want = str(meta.get(key + "_sha256") or "").strip().lower()
    if not want: raise ValueError(f"в version.json нет контрольной суммы файла обновления ({key})")
    ver = str(meta.get("version") or "")
    if not re.fullmatch(r"\d+(\.\d+)*", ver): raise ValueError("в version.json не указана версия")
    if vtuple(ver) <= vtuple(APP_VERSION):
        raise ValueError(f"версия {ver} не новее текущей {APP_VERSION} - обновление не нужно")
    if key == "script":
        inner = read_app_version(p)
        if inner != ver: raise ValueError(f"версия в файле ({inner}) не совпадает с version.json ({ver})")
    if hashlib.sha256(p.read_bytes()).hexdigest() != want:
        raise ValueError("контрольная сумма не совпала - файл повреждён или подменён")
    return ver

_EXTRA_NAME_RE = re.compile(r"^[A-Za-z0-9_]+\.py$")

def update_extra_files(meta):
    """Дополнительные модули обновления из version.json: {имя: sha256}."""
    files = (meta or {}).get("files") or {}
    if not isinstance(files, dict): raise ValueError("поле files в version.json повреждено")
    out = {}
    for name, sha in files.items():
        if not _EXTRA_NAME_RE.match(str(name)):
            raise ValueError(f"недопустимое имя файла обновления: {name}")
        out[str(name)] = str(sha or "").strip().lower()
    return out

def check_update():
    """Читает version.json из источника обновлений."""
    loc = update_meta_path()
    if not loc: raise ValueError("в config.txt не задан UPDATE_SOURCE")
    try:
        if IS_URL(loc):
            from urllib.request import urlopen
            with urlopen(loc, timeout=20) as r: m = json.loads(r.read().decode("utf-8-sig"))
        else: m = json.loads(Path(loc).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise ValueError(f"источник обновлений недоступен: {loc} ({e})")
    if not isinstance(m, dict):
        raise ValueError("version.json повреждён")
    verify_update_meta(m)
    v = str(m.get("version", "0") or "0")
    return {"loc": loc, "m": m, "version": v, "newer": vtuple(v) > vtuple(APP_VERSION), "notes": m.get("notes", "")}

UPDATE_CHECK = {"next": 0.0, "info": None, "busy": False}
UPDATE_EVERY, UPDATE_RETRY = 6 * 3600, 30 * 60   # при успехе — раз в 6 часов, после ошибки — через 30 минут
UPDATE_LOCK = threading.Lock()

def remote_update_check():
    """Фоновая проверка источника обновлений. Не блокирует страницы и запуск."""
    with UPDATE_LOCK:
        if UPDATE_CHECK["busy"] or time.monotonic() < UPDATE_CHECK["next"]: return
        UPDATE_CHECK["busy"] = True
    def work():
        info = None
        try: info = check_update()
        except Exception as e: log.info("Проверка обновлений не удалась: %s", e)
        with UPDATE_LOCK:
            if info is not None: UPDATE_CHECK["info"] = info if info["newer"] else None
            UPDATE_CHECK["next"] = time.monotonic() + (UPDATE_EVERY if info is not None else UPDATE_RETRY)
            UPDATE_CHECK["busy"] = False
    threading.Thread(target=work, daemon=True).start()

def update_notice():
    """Сведения о новой версии для плашки на главной странице или None."""
    with UPDATE_LOCK: return UPDATE_CHECK["info"]

def auto_update_loop():
    """Раз в 30 минут. Ночью (2–5 часов) сама ставит обновление, если включено автообновление."""
    time.sleep(300)
    while True:
        try:
            if (INSTALLED and FROZEN and cfg("AUTO_UPDATE", "0") == "1"
                    and datetime.now().hour in (2, 3, 4, 5)):
                info = check_update()
                if info["newer"] and info["m"].get("setup"):
                    log.info("Автообновление: ставлю %s", info["version"])
                    install_update(download_update(info), info["m"])
                    threading.Timer(2, do_restart).start()
                    return
        except Exception as e:
            log.info("Автообновление не удалось: %s", e)
        time.sleep(1800)

def download_update(info):
    """Установленная копия берёт установщик, портативная — exe, запуск из исходников — app.py."""
    key = "script" if not FROZEN else ("setup" if INSTALLED and info["m"].get("setup") else "exe")
    name = info["m"].get(key)
    if not name: raise ValueError(f"в version.json нет поля «{key}» для этого типа программы")
    dest_name = {"setup": "OrdersPanelSetup.exe", "exe": "OrdersPanel.new.exe", "script": "app.new.py"}[key]
    UPDATE_TMP.mkdir(exist_ok=True); dest = UPDATE_TMP / dest_name
    try:
        if IS_URL(info["loc"]):
            from urllib.parse import urljoin; from urllib.request import urlopen
            with urlopen(urljoin(info["loc"], name), timeout=120) as r, open(dest, "wb") as out: shutil.copyfileobj(r, out)
        else: shutil.copy(Path(info["loc"]).parent / name, dest)
        check_update_file(dest, info["m"])        # контрольная сумма и версия проверяются всегда
        if key == "script":                      # к app.py прилагаются модули orders_*.py
            for fname, want_sha in update_extra_files(info["m"]).items():
                edest = UPDATE_TMP / fname
                if IS_URL(info["loc"]):
                    from urllib.parse import urljoin; from urllib.request import urlopen
                    with urlopen(urljoin(info["loc"], fname), timeout=120) as r, open(edest, "wb") as out:
                        shutil.copyfileobj(r, out)
                else:
                    shutil.copy(Path(info["loc"]).parent / fname, edest)
                if hashlib.sha256(edest.read_bytes()).hexdigest() != want_sha:
                    edest.unlink(missing_ok=True)
                    raise ValueError(f"контрольная сумма файла {fname} не совпала")
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return dest

def verify_update(p):
    data = p.read_bytes()
    if FROZEN:
        if data[:2] != b"MZ" or len(data) < 1_000_000: raise ValueError("это не программа .exe")
    else:
        src = data.decode("utf-8-sig"); compile(src, "app.py", "exec")
        if "APP_VERSION" not in src or "Flask(" not in src: raise ValueError("это не файл app.py этой программы")

PENDING_SETUP = False          # True: после выхода нужно запустить установщик
SETUP_BAT = DATA_ROOT / "install_update.bat"
WATCHDOG = DATA_ROOT / "update_watchdog.ps1"
HEALTH = DATA_ROOT / "update_health.json"

WATCHDOG_PS1 = """param([string]$Target,[string]$Old,[string]$Health,[string]$Version,[int]$Wait=150,[switch]$NoStart)
$deadline=(Get-Date).AddSeconds($Wait)
while((Get-Date) -lt $deadline){
  Start-Sleep -Seconds 3
  if(Test-Path $Health){
    try{ $h=Get-Content $Health -Raw | ConvertFrom-Json }catch{ continue }
    if($h.version -eq $Version){ exit 0 }
  }
}
Copy-Item -LiteralPath $Old -Destination $Target -Force -ErrorAction SilentlyContinue
if(-not $NoStart){ Start-Process -FilePath $Target }
exit 1
"""

def write_health():
    """Отметка «новая версия запустилась». По ней сторож понимает, что откат не нужен."""
    try:
        HEALTH.write_text(json.dumps({"version": APP_VERSION, "at": iso_now()}), encoding="utf-8")
    except OSError: pass

def _prepare_setup_update(p, old_exe, new_version):
    """Тихая установка после выхода и сторож: если новая версия не запустилась,
    он вернёт старый exe. !autostart,!desktopicon сохраняют выбор пользователя."""
    runner = UPDATE_TMP / "OrdersPanelSetup.exe"
    runner.unlink(missing_ok=True)
    shutil.move(str(p), runner)
    WATCHDOG.write_text(WATCHDOG_PS1, encoding="utf-8-sig")
    try: HEALTH.unlink(missing_ok=True)
    except OSError: pass
    args = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
            "/CLOSEAPPLICATIONS", '/MERGETASKS="!autostart,!desktopicon"',
            f'/LOG="{DATA_ROOT / "install.log"}"']
    watch = (f'powershell -NoProfile -ExecutionPolicy Bypass -File "{WATCHDOG}" '
             f'-Target "{SELF}" -Old "{old_exe}" -Health "{HEALTH}" -Version "{new_version}"')
    SETUP_BAT.write_text(
        "@echo off\r\nchcp 65001 >nul\r\ntimeout /t 2 /nobreak >nul\r\n"
        f'start "" /wait "{runner}" ' + " ".join(args) + "\r\n"
        + watch + "\r\ndel \"%~f0\"\r\n",
        encoding="utf-8")


def install_update(p, meta=None):
    global PENDING_SETUP
    check_update_file(p, meta)
    key = update_key(p, meta)
    verify_update(p)
    snap = make_backup("before-update")          # страховка перед сменой версии и схемы базы
    if not snap:
        raise RuntimeError("не удалось создать снимок базы перед обновлением")
    log.info("Снимок перед обновлением: %s", snap.name)
    bk = DATA_ROOT / "backup"; bk.mkdir(exist_ok=True)       # копия текущей версии на случай отката
    old_exe = bk / f"{SELF.stem}_v{APP_VERSION}_{datetime.now():%Y%m%d_%H%M%S}{SELF.suffix}"
    shutil.copy2(SELF, old_exe)
    if FROZEN and key == "setup":                       # установленная копия: тихий установщик
        _prepare_setup_update(p, old_exe, str(meta.get("version") or "")); PENDING_SETUP = True
    elif FROZEN:                                        # exe нельзя заменить на ходу: меняет скрипт после выхода
        new = SELF.with_name("OrdersPanel.new.exe"); new.unlink(missing_ok=True); shutil.move(str(p), new)
        UPDATE_BAT.write_text("@echo off\r\nchcp 65001 >nul\r\nset \"_MEIPASS2=\"\r\nset \"_PYI_APPLICATION_HOME_DIR=\"\r\nset \"_PYI_ARCHIVE_FILE=\"\r\nset \"_PYI_PARENT_PROCESS_LEVEL=\"\r\nset \"_PYI_SPLASH_IPC=\"\r\nset PYINSTALLER_RESET_ENVIRONMENT=1\r\nset n=0\r\n:w\r\nset /a n+=1\r\nif %n% gtr 90 exit /b 1\r\n"
            f'timeout /t 1 >nul\r\nmove /Y "{new}" "{SELF}" >nul 2>&1\r\nif errorlevel 1 goto w\r\n'
            f'start "" "{SELF}"\r\ndel "%~f0"\r\n', encoding="utf-8")
    else:
        shutil.copy2(p, SELF); p.unlink(missing_ok=True)
        for fname, want_sha in update_extra_files(meta or {}).items():
            src = UPDATE_TMP / fname
            if src.is_file() and hashlib.sha256(src.read_bytes()).hexdigest() == want_sha:
                shutil.copy2(src, SELF.parent / fname)

RELAUNCH_BAT = DATA_ROOT / "relaunch.bat"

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
            if PENDING_SETUP:   # тихое обновление через установщик
                cmd = ["cmd", "/c", str(SETUP_BAT)]
            elif plain:   # даём старой копии полностью закрыться и убрать свою временную папку, потом запускаем новую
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
    for d in (BASE / "update", BASE / "updates", BASE, DATA_ROOT / "update", DATA_ROOT / "updates"):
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
        with open(DATA_ROOT / "build.log", "a", encoding="utf-8") as f: f.write(str(msg) + "\n")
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
    work = DATA_ROOT / "build_work"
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

PORTABLE_CONFIG = """# Папка данных на новом компьютере. Укажите свой путь или оставьте строку закрытой:
# тогда папка storage создастся рядом с программой.
# STORAGE_ROOT=D:\\Заказы

HOST=127.0.0.1
PORT=5000

# Обновления: папка updates рядом с программой
UPDATE_SOURCE=updates
"""

PORTABLE_README = """ПАНЕЛЬ ЗАКАЗОВ — ПЕРЕНОС НА ДРУГОЙ КОМПЬЮТЕР

1. Скопируйте эту папку на новый компьютер, например в C:\\OrdersPanel.
2. Откройте config.txt блокнотом.
   - Если нужна отдельная папка для заказов, уберите # в строке STORAGE_ROOT
     и укажите свой путь, например STORAGE_ROOT=D:\\Заказы.
   - Если строку не менять, папка storage создастся рядом с программой.
3. Запустите OrdersPanel.exe двойным щелчком.
4. Если Windows покажет синее окно SmartScreen, нажмите «Подробнее»,
   затем «Выполнить в любом случае».
5. Программа откроет окно с адресом http://127.0.0.1:5000.

ПЕРЕНОС СТАРЫХ ЗАКАЗОВ
- Скопируйте с этого компьютера папку данных: orders.db, secret.key и файлы заказов.
- Укажите путь к ней в строке STORAGE_ROOT файла config.txt.
- Не запускайте две копии программы с одной и той же папкой данных.

ОБНОВЛЕНИЯ
- Папка updates рядом с программой. В ней лежат version.json и OrdersPanel.exe новой версии.
- Меню «Обновление» в программе проверит и установит новую версию.
"""

@app.route("/portable.zip")
@manager_only
def portable_zip():
    """Пакет для другого компьютера: программа, пустой config.txt и инструкция."""
    import tempfile
    tmp = Path(tempfile.gettempdir()) / f"orderspanel_portable_{secrets.token_hex(4)}.zip"
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            if FROZEN:
                zf.write(SELF, "OrdersPanel.exe", compress_type=zipfile.ZIP_STORED)
            else:
                zf.write(SELF, "app.py", compress_type=zipfile.ZIP_DEFLATED)
            zf.writestr("config.txt", PORTABLE_CONFIG)
            zf.writestr("ПРОЧТИ_МЕНЯ.txt", PORTABLE_README)
        resp = send_file(tmp, as_attachment=True, download_name=f"OrdersPanel_{APP_VERSION}.zip")
    except Exception as e:
        tmp.unlink(missing_ok=True)
        flash(f"Не удалось собрать пакет: {e}")
        return redirect(url_for("update_page"))
    def _cleanup(p):
        try: p.unlink(missing_ok=True)
        except OSError: pass
    resp.call_on_close(lambda: _cleanup(tmp))
    threading.Timer(120, _cleanup, args=(tmp,)).start()
    return resp

def update_view(**kw):
    return render("update", mode="exe" if FROZEN else "script", src=update_source(),
                  found=safe_find(), base_dir=BASE,
                  auto=cfg("AUTO_UPDATE", "0") == "1", installed=INSTALLED, **kw)

@app.route("/update/auto", methods=["POST"])
@manager_only
def update_auto():
    st = load_settings(); st["AUTO_UPDATE"] = "1" if request.form.get("auto") else "0"; save_settings(st)
    flash("Автообновление включено" if st["AUTO_UPDATE"] == "1" else "Автообновление выключено")
    return redirect(url_for("update_page"))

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
    name = "".join(ch for ch in Path(f.filename).name if ch.isalnum() or ch in "._-") or ("upload" + ext)
    UPDATE_TMP.mkdir(exist_ok=True); p = UPDATE_TMP / name; f.save(p)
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

def cleanup_old_logs(days=180):
    """Удаляет старые записи журналов и обновляет статистику SQLite."""
    cut = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    cut_short = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        with closing(_connect(DB_PATH)) as c, c:
            c.execute("DELETE FROM audit WHERE at<?", (cut,))
            c.execute("DELETE FROM login_log WHERE at<?", (cut,))
            c.execute("DELETE FROM login_fails WHERE at<?", (cut_short,))
            c.execute("DELETE FROM rate_events WHERE at<?", (cut_short,))
            c.execute("PRAGMA optimize")
    except sqlite3.Error as e:
        log.warning("Чистка журналов не выполнена: %s", e)

def maybe_vacuum():
    """Сжимает базу, если в ней много свободных страниц и на диске достаточно места."""
    try:
        with closing(_connect(DB_PATH)) as c:
            page = c.execute("PRAGMA page_count").fetchone()[0] or 0
            free = c.execute("PRAGMA freelist_count").fetchone()[0] or 0
            psize = c.execute("PRAGMA page_size").fetchone()[0] or 4096
            if page < 1000 or free < 200 or free / page < 0.25:
                return False
            need = page * psize
            if shutil.disk_usage(DB_PATH.parent).free < need * 2:
                return False
            c.execute("VACUUM")
            return True
    except (sqlite3.Error, OSError) as e:
        log.warning("Сжатие базы не выполнено: %s", e)
        return False

def maintenance_loop():
    """Раз в сутки чистит старые журналы и при необходимости сжимает базу."""
    while True:
        time.sleep(24 * 3600)
        cleanup_old_logs()
        maybe_vacuum()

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
                 f"Срок сдачи {fmt_date(o['deadline'])}", f"/order/{o['id']}", iso_now()))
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

app.jinja_env.filters["ru_date"] = fmt_date

def touch(oid):
    db().execute("UPDATE orders SET updated_at=? WHERE id=?", (iso_now(), oid)); db().commit()

def kv_get(k, d=""):
    r = db().execute("SELECT value FROM kv WHERE key=?", (k,)).fetchone(); return r["value"] if r else d

def kv_set(k, v):
    db().execute("INSERT OR REPLACE INTO kv(key,value) VALUES(?,?)", (k, str(v))); db().commit()

def ui_prefs_get(uid):
    """Свёрнутые разделы пользователя: server-side, чтобы не терялись при смене порта."""
    try:
        rows = db().execute("SELECT key, value FROM ui_prefs WHERE user_id=?", (uid,)).fetchall()
    except sqlite3.Error:
        return {}
    return {r["key"]: r["value"] for r in rows}

def ui_prefs_set(uid, key, value):
    db().execute("INSERT OR REPLACE INTO ui_prefs(user_id,key,value,updated) VALUES(?,?,?,?)",
                 (uid, key, value, iso_now()))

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
    audit("archive", "order", oid, note=reason)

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
    audit("restore", "order", oid)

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
            except Exception as e: log.warning("Ошибка автоархивации: %s", e)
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
            "long_side": int(kv_get("agent_long_side", "2000")),
            "limit_month": int(kv_get("agent_limit_month", "0") or 0)}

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

def agent_month_usage():
    """Расход токенов с первого числа месяца."""
    start = date.today().replace(day=1).isoformat()
    try:
        r = db().execute("SELECT COUNT(*), COALESCE(SUM(tokens_in+tokens_out),0) FROM agent_runs "
                         "WHERE status='done' AND created>=?", (start,)).fetchone()
        return int(r[0] or 0), int(r[1] or 0)
    except sqlite3.Error:
        return 0, 0

def agent_guard(oid):
    o = get_order(oid)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return o, False
    if not agent_key(): flash("Агент не подключён: нужен ключ API (раздел «ИИ-агент»)."); return o, False
    limit = agent_cfg()["limit_month"]
    if limit:
        _, used = agent_month_usage()
        if used >= limit:
            flash(f"Месячный лимит токенов исчерпан: {used} из {limit}. Увеличьте лимит в разделе «ИИ-агент».")
            return o, False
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
    mruns, mtokens = agent_month_usage()
    return render("agent", ag=agent_cfg(), key_mask=mask_key(key) if key else "", key_env=bool(os.environ.get("ANTHROPIC_API_KEY")),
                  samples=samples, models=AGENT_MODELS, studying=any(x["status"] == "studying" for x in samples), has_pil=has_pil,
                  usage={"runs": runs[0], "tin": runs[1], "tout": runs[2], "limit": agent_cfg()["limit_month"],
                         "month_runs": mruns, "month_tokens": mtokens})

@app.route("/agent/settings", methods=["POST"])
@manager_only
def agent_settings_save():
    f, back = request.form, redirect(url_for("agent_page"))
    model = f.get("model", "").strip()
    if not re.fullmatch(r"[\w.\-]{3,60}", model): flash("Название модели указано неверно"); return back
    try:
        mp, mi, ls = int(f.get("max_pages", "3")), int(f.get("max_images", "10")), int(f.get("long_side", "2000"))
        limit = int(f.get("limit_month", "0") or 0)
        if not (1 <= mp <= 8 and 1 <= mi <= 20 and 800 <= ls <= 4000) or not (0 <= limit <= 100000000): raise ValueError
    except ValueError: flash("Проверьте числа: страниц 1–8, изображений 1–20, размер 800–4000 px, лимит от 0"); return back
    st, key = load_settings(), f.get("api_key", "").strip()
    if f.get("clear_key"): st.pop("ANTHROPIC_API_KEY", None)
    elif key: st["ANTHROPIC_API_KEY"] = key
    try: save_settings(st)
    except OSError as e: flash(f"Не удалось сохранить ключ: {e}"); return back
    kv_set("agent_model", model); kv_set("agent_brand", f.get("brand", "").strip()); kv_set("agent_brief", f.get("brief", "").strip())
    kv_set("agent_max_pages", mp); kv_set("agent_max_images", mi); kv_set("agent_long_side", ls)
    kv_set("agent_limit_month", limit)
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
SYNC_STAMP = {}                                     # метки папок: быстрый режим не перебирает неизменённые заказы

def dirs_stamp(o):
    base = order_base(o)
    parts = []
    for sub in KINDS.values():
        try: parts.append((sub, (base / sub).stat().st_mtime_ns))
        except OSError: parts.append((sub, None))
    return tuple(parts)
SYNC_FRESH = 3                                          # файлы моложе N секунд пропускаем: возможно, ещё копируются
SYNC_SKIP_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
SYNC_SKIP_SUFFIX = (".tmp", ".part", ".crdownload", ".download", ".partial", ".packing")

def sync_skip(name):
    n = name.lower()
    return n.startswith((".", "~$")) or n in SYNC_SKIP_NAMES or n.endswith(SYNC_SKIP_SUFFIX)

def sync_order(o, quick=False):
    """Приводит список файлов заказа в соответствие с папками на диске. True, если что-то изменилось.
    quick=True: пропускает заказ, если папки не менялись с прошлого прохода."""
    base = order_base(o)
    if not base.is_dir(): return False                   # папки нет (диск отключён, заказ переносится): ничего не удаляем
    stamp = dirs_stamp(o)
    if quick and SYNC_STAMP.get(o["id"]) == stamp: return False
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
    SYNC_STAMP[o["id"]] = stamp
    if changed and not o["archived"]: touch(o["id"])
    return changed

def sync_all(max_age=0, full=False):
    """Синхронизирует все заказы (и активные, и в архиве). max_age: не чаще, чем раз в N секунд.
    full=True — полный обход (фоновая задача), иначе только изменившиеся папки."""
    if time.time() - LAST_SYNC[0] < max_age: return 0
    n = 0
    with SYNC_LOCK:
        LAST_SYNC[0] = time.time()
        for o in db().execute("SELECT * FROM orders").fetchall():
            try: n += 1 if sync_order(o, quick=not full) else 0
            except Exception as e: log.warning("Синхронизация файлов заказа №%s: %s", o["id"], e)
    return n

def start_file_sync():
    try: every = int(cfg("SYNC_SECONDS", "10"))          # SYNC_SECONDS=0 в config.txt - выключить
    except ValueError: every = 10
    if every <= 0: return
    def loop():
        time.sleep(5)
        while True:
            try:
                with app.app_context(): sync_all(full=True)
            except Exception as e: log.warning("Ошибка синхронизации файлов: %s", e)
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

@app.route("/settings/docs", methods=["POST"])
@manager_only
def settings_docs():
    st = load_settings()
    for k in ("COMPANY_NAME", "COMPANY_INN", "COMPANY_ADDRESS", "COMPANY_PHONE", "COMPANY_EMAIL",
              "COMPANY_BANK", "COMPANY_SIGN", "QUOTE_TERMS", "SESSION_HOURS"):
        v = (request.form.get(k) or "").strip()
        if v: st[k] = v
        else: st.pop(k, None)
    try:
        save_settings(st); flash("Реквизиты сохранены" + (" (срок сессии — после перезапуска)" if request.form.get("SESSION_HOURS") else ""))
    except OSError as e:
        flash(f"Не удалось сохранить: {e}")
    return redirect(url_for("settings_docs_page"))

@app.route("/settings")
@manager_only
def settings_page():
    return render("settings", st=load_settings())

@app.route("/activate", methods=["GET", "POST"])
def activate():
    """Страница активации/продления подписки."""
    st, info = license_status()
    mid = info.get("machine") or machine_id()
    if request.method == "POST":
        key = (request.form.get("key") or "").strip()
        ok, res = activate_license(key)
        if ok:
            flash(f"Подписка активирована до {res['expiry']}")
            return redirect(url_for("index"))
        flash(f"Не удалось активировать: {res}")
    # сообщение
    if st == "expired":
        title = "Пробный период истёк"
        sub = "Вы можете продлить подписку"
    elif st == "trial":
        title = "Пробный период"
        sub = f"Осталось дней: {info.get('left', 0)}"
    elif info.get("reason") == "owner":
        title = "Подписка не нужна"
        sub = "Вы владелец программы: на этой машине ключ не требуется."
    else:
        title = "Подписка активна"
        sub = f"Действует до {info.get('until')}"
    body = (f"<h2 style='font-size:22px;margin:0 0 4px'>{_html.escape(title)}</h2>"
            f"<p style='font-size:12px;color:#64748b;margin:0 0 16px'>{_html.escape(sub)}</p>")
    if info.get("reason") == "machine-mismatch":
        body += (f"<p class='warn'>Ключ выдан для другой машины: "
                 f"<code>{_html.escape(str(info.get('machine') or '?'))}</code>. "
                 f"Текущий Machine ID: <code>{_html.escape(mid)}</code>.</p>")
    body += (f"<p class='mute'>Идентификатор этой машины: <code id='mid'>{_html.escape(mid)}</code> "
             f"<button type='button' onclick=\"navigator.clipboard.writeText(document.getElementById('mid').textContent)\">Копировать</button><br>"
             f"Передайте его администратору для получения ключа.</p>"
             f"<form method=post>"
             f"<label>Ключ подписки</label>"
             f"<input name=key placeholder='OPS2-...' required style='font-family:monospace'>"
             f"<button>Активировать</button></form>")
    return simple_page("Подписка", body)

@app.route("/license/status")
def license_status_page():
    st, info = license_status()
    return {"state": st, "info": info}

def _fmt_date(raw):
    """Дата ISO в вид ДД.ММ.ГГГГ. Пустая строка, если даты нет."""
    raw = str(raw or "").strip()
    try:
        return datetime.fromisoformat(raw).strftime("%d.%m.%Y")
    except ValueError:
        return raw[:10]

@app.route("/settings/license", methods=["GET", "POST"])
@manager_only
def settings_license_page():
    if not is_superadmin():
        abort(403)
    st, info = license_status()
    mid_self = machine_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "set_trial":
            try:
                days = int(request.form.get("trial_days", "14") or "14")
            except ValueError:
                days = 14
            try:
                r = _license_row()
                if r is None:
                    db().execute("INSERT INTO license_state(id, trial_started_at, trial_days, machine_id, last_seen) VALUES(1,?,?,?,?)",
                                 (iso_now(), days, machine_id(), iso_now()))
                else:
                    db().execute("UPDATE license_state SET trial_days=? WHERE id=1", (days,))
                db().commit()
                r = db().execute("SELECT * FROM license_state WHERE id=1").fetchone()
                if r is not None:
                    _sync_license_state(r)
                owner_log_add("trial", days=days)
                flash(f"Срок пробного периода: {days} дней")
            except Exception as e:
                flash(f"Ошибка: {e}")
        elif action == "reset":
            try:
                db().execute("UPDATE license_state SET licensed_until=NULL, license_key=NULL, trial_started_at=?, trial_days=14 WHERE id=1", (iso_now(),))
                db().commit()
                r = db().execute("SELECT * FROM license_state WHERE id=1").fetchone()
                if r is not None:
                    _sync_license_state(r)
                owner_log_add("reset", note="лицензия сброшена")
                flash("Лицензия сброшена, пробный период начат заново")
            except Exception as e:
                flash(f"Ошибка: {e}")
    until = _fmt_date(info.get("until"))
    if st == "trial":
        status_title = "Пробный период"
        facts = [("Начало пробного периода", _fmt_date(info.get("started")) or "—"),
                 ("Срок", "%s дн." % (info.get("days") or 0)),
                 ("Осталось", "%s дн." % max(0, int(info.get("left") or 0)))]
    elif st == "licensed" and info.get("reason") == "owner":
        status_title = "Лицензия не требуется"
        facts = [("Причина", "вы владелец программы")]
    elif st == "licensed":
        status_title = "Лицензия активна"
        facts = [("Действует до", until)] if until else []
    else:
        status_title = "Срок истёк"
        facts = [("Был до", until)] if until else []
    note = ""
    if info.get("reason") == "machine-mismatch":
        note = "Ключ выдан для другой машины: %s" % (info.get("machine") or "?")
    return render("license", st=st, info=info or {}, mid=mid_self, facts=facts,
                  note=note, status_title=status_title)

@app.route("/settings/general")
@manager_only
def settings_general_page():
    try: free = human(shutil.disk_usage(STORAGE_ROOT).free)
    except OSError: free = "?"
    return render("settings_general", net=network_info(), stor_src=storage_source(), free=free, note=STORAGE_NOTE,
                  settings_file=SETTINGS, st=load_settings())

@app.route("/settings/notifications")
@manager_only
def settings_notifications_page():
    return render("settings_notifications", st=load_settings(),
                  intake_url=url_for("intake_webhook", token=intake_token(), _external=True))

@app.route("/settings/docs", methods=["GET"])
@manager_only
def settings_docs_page():
    return render("settings_docs", st=load_settings())

@app.route("/settings/intake")
@manager_only
def settings_intake_page():
    return render("settings_intake", intake_url=url_for("intake_webhook", token=intake_token(), _external=True))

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
    if not name.endswith(".zip") or not p.is_file() or p.parent != BACKUP_DIR:
        flash("Снимок не найден"); return redirect(url_for("backups_page"))
    ok, msg = verify_backup(p)
    if not ok:
        flash(f"Снимок повреждён ({msg}) — восстановление отменено"); return redirect(url_for("backups_page"))
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        with zipfile.ZipFile(p) as zf: zf.extractall(td)
        td = Path(td)
        if not (td / "orders.db").exists():
            flash("В снимке нет orders.db — восстановление отменено"); return redirect(url_for("backups_page"))
        safety = make_backup("before-restore")       # страховка: текущее состояние не теряется
        if not safety:
            flash("Не удалось сделать страховочный снимок — восстановление отменено"); return redirect(url_for("backups_page"))
        cur = g.pop("db", None)                      # отпускаем файл базы перед заменой
        if cur: cur.close()
        for suffix in ("-wal", "-shm"):
            Path(str(DB_PATH) + suffix).unlink(missing_ok=True)
        tmp = DB_PATH.parent / (DB_PATH.name + ".restore")
        shutil.copy2(td / "orders.db", tmp)
        for attempt in range(5):                      # на Windows файл может быть ещё занят другим потоком
            try:
                os.replace(tmp, DB_PATH); break
            except OSError:
                if attempt == 4:
                    tmp.unlink(missing_ok=True)
                    flash("База занята другим процессом — закройте программу и повторите восстановление")
                    return redirect(url_for("backups_page"))
                time.sleep(0.4)
        if (td / "secret.key").exists(): shutil.copy2(td / "secret.key", KEY_PATH)
        if (td / "settings.json").exists(): shutil.copy2(td / "settings.json", SETTINGS)
    flash(f"Восстановлено из {name}. Текущая база сохранена в снимке {safety.name}. Перезапустите программу.")
    return redirect(url_for("backups_page"))

@app.route("/audit")
@manager_only
def audit_page():
    entity = (request.args.get("entity") or "").strip()
    eid = (request.args.get("eid") or "").strip()
    action = (request.args.get("action") or "").strip()
    where, args = [], []
    if entity: where.append("entity=?"); args.append(entity)
    if eid.isdigit(): where.append("entity_id=?"); args.append(int(eid))
    if action: where.append("action=?"); args.append(action)
    sql = "SELECT * FROM audit" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT 200"
    rows = db().execute(sql, args).fetchall()
    return render("audit", rows=rows, entity=entity, eid=eid, action=action)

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
    rows = db().execute("SELECT t.*, c.name AS client_name, "
                        "(SELECT COUNT(*) FROM order_template_tasks tt WHERE tt.template_id=t.id) AS n_tasks, "
                        "(SELECT COUNT(*) FROM order_template_items ti WHERE ti.template_id=t.id) AS n_items "
                        "FROM order_templates t LEFT JOIN clients c ON c.id=t.client_id ORDER BY t.id DESC").fetchall()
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
    db().execute("DELETE FROM order_template_tasks WHERE template_id=?", (tid,))
    db().execute("DELETE FROM order_template_items WHERE template_id=?", (tid,))
    db().execute("DELETE FROM order_templates WHERE id=?", (tid,)); db().commit(); flash("Шаблон удалён")
    return redirect(url_for("templates_page"))

@app.route("/template/<int:tid>/apply", methods=["POST"])
@manager_only
def template_apply(tid):
    tpl = db().execute("SELECT * FROM order_templates WHERE id=?", (tid,)).fetchone()
    if not tpl: flash("Шаблон не найден"); return redirect(url_for("templates_page"))
    deadline = (date.today() + timedelta(days=tpl["deadline_days"] or 0)).isoformat() if (tpl["deadline_days"] or 0) else ""
    cur = db().execute("INSERT INTO orders(title,description,client_id,deadline,status,folder,created,created_iso,updated_at,assignee_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (tpl["title"], tpl["description"], tpl["client_id"], deadline, "Новый", "", iso_now(), iso_now(), iso_now(), None))
    oid = cur.lastrowid
    # перенос задач и позиций КП из шаблона
    for t in db().execute("SELECT * FROM order_template_tasks WHERE template_id=? ORDER BY id", (tid,)).fetchall():
        db().execute("INSERT INTO tasks(order_id,title,description,assignee_id,due,status,priority,created,updated,created_by) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (oid, t["title"], t["description"] or "", None, "", "Новая", t["priority"] or 0,
                      iso_now(), iso_now(), g.user["id"]))
    for i in db().execute("SELECT * FROM order_template_items WHERE template_id=? ORDER BY id", (tid,)).fetchall():
        db().execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)",
                     (oid, i["name"], i["qty"] or 1, i["price"] or 0))
    db().commit()
    audit("create", "order", oid, note=f"из шаблона «{tpl['name']}»")
    flash("Заказ создан из шаблона")
    return redirect(url_for("order", oid=oid))

@app.route("/order/<int:oid>/template", methods=["POST"])
@manager_only
def order_template_save(oid):
    """Сохраняет заказ как шаблон: описание, задачи и позиции КП."""
    o = get_order(oid)
    title = (o["title"] or "").strip() or "Без названия"
    name = (request.form.get("name") or "").strip()[:80] or f"Шаблон: {title}"[:80]
    days = 0
    if o["deadline"]:
        try: days = max(0, (date.fromisoformat(o["deadline"]) - date.today()).days)
        except ValueError: days = 0
    cur = db().execute("INSERT INTO order_templates(name,title,description,client_id,deadline_days,created_by,created) VALUES(?,?,?,?,?,?,?)",
                       (name, title, o["description"] or "", o["client_id"], days, g.user["id"], iso_now()))
    tid = cur.lastrowid
    for t in db().execute("SELECT title, description, priority FROM tasks WHERE order_id=? ORDER BY id", (oid,)).fetchall():
        db().execute("INSERT INTO order_template_tasks(template_id,title,description,priority) VALUES(?,?,?,?)",
                     (tid, t["title"], t["description"] or "", t["priority"] or 0))
    for i in db().execute("SELECT name, qty, price FROM quote_items WHERE order_id=? ORDER BY id", (oid,)).fetchall():
        db().execute("INSERT INTO order_template_items(template_id,name,qty,price) VALUES(?,?,?,?)",
                     (tid, i["name"], i["qty"] or 1, i["price"] or 0))
    db().commit()
    audit("template", "order_template", tid, note=f"из заказа №{oid}")
    flash(f"Шаблон «{name}» сохранён")
    return redirect(url_for("templates_page"))

@app.route("/settings/storage", methods=["POST"])
@manager_only
def settings_storage():
    back = redirect(url_for("settings_general_page"))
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
    return render("settings_general", done=True)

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
    back = redirect(url_for("settings_general_page"))
    if os.environ.get("HOST") or os.environ.get("PORT"):
        flash("Адрес или порт заданы переменной окружения - из программы их не сменить"); return back
    port = request.form.get("port", "").strip()
    if not port.isdigit() or not 1024 <= int(port) <= 65535:
        flash("Порт - число от 1024 до 65535"); return back
    st = load_settings(); st["HOST"] = "0.0.0.0" if request.form.get("lan") else "127.0.0.1"; st["PORT"] = port
    try: save_settings(st)
    except OSError as e: flash(f"Не удалось сохранить настройку: {e}"); return back
    threading.Timer(1.5, lambda: do_restart(plain=True)).start()
    return render("settings_general", done=True)

@app.route("/settings/firewall", methods=["POST"])
@manager_only
def settings_firewall():
    back = redirect(url_for("settings_general_page"))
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
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_FROM", "SMTP_TO", "BACKUP_CLOUD_DIR", "HOURLY_RATE",
              "COMPANY_NAME", "COMPANY_INN", "COMPANY_ADDRESS", "COMPANY_PHONE", "COMPANY_EMAIL", "COMPANY_BANK", "COMPANY_SIGN", "QUOTE_TERMS", "SESSION_HOURS",
              "PAY_LINK_TEMPLATE", "AUTO_NOTIFY_STATUSES", "IMAP_HOST", "IMAP_PORT", "IMAP_USER",
              "IMAP_FOLDER", "IMAP_INTERVAL", "REPLY_REMIND_DAYS"):
        v = (request.form.get(k) or "").strip()
        if v: st[k] = v
        else: st.pop(k, None)
    st["AUTO_NOTIFY"] = "1" if request.form.get("AUTO_NOTIFY") else "0"
    st["AUTO_REMIND_DEBT"] = "1" if request.form.get("AUTO_REMIND_DEBT") else "0"
    st["WINDOWS_NOTIFY"] = "1" if request.form.get("WINDOWS_NOTIFY") else "0"
    st["WEEKLY_SUMMARY"] = "1" if request.form.get("WEEKLY_SUMMARY") else "0"
    st.setdefault("AUTO_NOTIFY_STATUSES", "На проверке,Выполнен")
    st["IMAP_SSL"] = "1" if request.form.get("IMAP_SSL") else "0"
    pw = (request.form.get("SMTP_PASS") or "").strip()
    if pw: st["SMTP_PASS"] = pw
    if request.form.get("clear_smtp_pass"): st.pop("SMTP_PASS", None)
    ipw = (request.form.get("IMAP_PASS") or "").strip()
    if ipw: st["IMAP_PASS"] = ipw
    if request.form.get("clear_imap_pass"): st.pop("IMAP_PASS", None)
    try:
        save_settings(st); flash("Настройки уведомлений сохранены")
        tok = (st.get("TELEGRAM_BOT_TOKEN") or "").strip()
        if tok and not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", tok):
            flash("Telegram: токен выглядит неверно. Нужен набор вида 123456:ABC… из @BotFather, а не имя бота")
    except OSError as e:
        flash(f"Не удалось сохранить: {e}")
    return redirect(url_for("settings_notifications_page"))

@app.route("/settings/imap-check", methods=["POST"])
@manager_only
def settings_imap_check():
    if not imap_configured():
        flash("Заполните IMAP-сервер, логин и пароль")
        return redirect(url_for("settings_notifications_page"))
    try:
        n, err = fetch_imap_replies(limit=10)
        flash(f"Почта проверена. Новых ответов клиентов: {n}" + (f". {err}" if err else ""))
    except Exception as e:
        flash(f"Ошибка IMAP: {e}")
    return redirect(url_for("settings_notifications_page"))

@app.route("/settings/test-notify", methods=["POST"])
@manager_only
def settings_test_notify():
    ok, errors = notify_external("🔔 Тестовое уведомление из панели заказов")
    if ok and errors: flash("Отправлено. Ошибки других каналов: " + "; ".join(errors))
    elif ok: flash("Уведомление отправлено (проверьте Telegram/почту)")
    elif errors: flash("Не отправлено: " + "; ".join(errors))
    else: flash("Каналы не настроены: заполните Telegram или почту")
    return redirect(url_for("settings_notifications_page"))

@app.route("/settings/test-email", methods=["POST"])
@manager_only
def settings_test_email():
    to = (request.form.get("to") or "").strip()
    if not to:
        flash("Укажите адрес для проверки")
        return redirect(url_for("settings_notifications_page"))
    ok, err = smtp_send(to, "Проверка почты из панели заказов",
                        "Это тестовое письмо. Почта настроена верно.")
    flash(f"Письмо отправлено на {to}" if ok else f"Не отправлено: {err}")
    return redirect(url_for("settings_notifications_page"))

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

def client_photo_path(c):
    """Путь к файлу фото клиента. None, если файла нет или он пустой."""
    if not c["photo"]: return None
    p = client_dir(c) / c["photo"]
    try:
        if p.is_file() and p.stat().st_size > 0: return p
    except OSError: pass
    return None

def image_ok(path):
    """Проверка по первым байтам: файл похож на PNG, JPG, GIF или WEBP."""
    try: head = Path(path).read_bytes()[:12]
    except OSError: return False
    return (head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff")
            or head.startswith(b"GIF87a") or head.startswith(b"GIF89a")
            or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"))

def clean_photos():
    """Убирает из БД записи о фото, если файла нет. Возвращает число исправленных."""
    fixed = 0
    for c in db().execute("SELECT * FROM clients WHERE photo IS NOT NULL AND photo<>''").fetchall():
        if not client_photo_path(c):
            db().execute("UPDATE clients SET photo=NULL WHERE id=?", (c["id"],)); fixed += 1
    if fixed: db().commit()
    return fixed

def save_photo(c, f):
    if not f or not f.filename: return False
    ext = Path(f.filename).suffix.lower()
    if ext not in PHOTO_EXT:
        flash("Фото: допустимы файлы PNG, JPG, GIF, WEBP"); return False
    d = client_dir(c); d.mkdir(parents=True, exist_ok=True)
    if c["photo"]: (d / c["photo"]).unlink(missing_ok=True)
    name = f"фото_{int(time.time())}{ext}"; f.save(d / name)
    if not image_ok(d / name):                          # файл не картинка: не сохраняем запись
        (d / name).unlink(missing_ok=True)
        flash("Фото: файл повреждён или это не картинка. Фото не заменено."); return False
    db().execute("UPDATE clients SET photo=? WHERE id=?", (name, c["id"])); db().commit()
    return True

@app.route("/clients")
@manager_only
def clients():
    reg, q = request.args.get("regular") == "1", request.args.get("q", "").strip().lower()
    try: sleep_days = max(1, int((request.args.get("sleep") or "").strip() or 0))
    except ValueError: sleep_days = 0
    clean_photos()
    raw_rows = db().execute(
        "SELECT c.*, (SELECT COUNT(*) FROM orders o WHERE o.client_id=c.id) n, "
        "(SELECT MAX(COALESCE(NULLIF(o.created_iso,''), o.updated_at, '')) FROM orders o WHERE o.client_id=c.id) last_iso, "
        "(SELECT MAX(o.created) FROM orders o WHERE o.client_id=c.id) last_created "
        "FROM clients c " + ("WHERE regular=1" if reg else "")).fetchall()
    today = date.today()
    rows = []
    for r in raw_rows:
        d = dict(r)
        last_d = None
        iso = str(d.get("last_iso") or "")[:10]
        if iso:
            try: last_d = date.fromisoformat(iso)
            except ValueError: last_d = None
        if last_d is None:
            try: last_d = datetime.strptime(str(d.get("last_created") or "")[:16], "%d.%m.%Y %H:%M").date()
            except ValueError: last_d = None
        d["last_date"] = last_d.isoformat() if last_d else ""
        d["idle_days"] = (today - last_d).days if last_d else None
        if q and q not in f"{d['name']} {d['phone'] or ''} {d['email'] or ''}".lower(): continue
        if sleep_days and not (d["n"] and d["idle_days"] is not None and d["idle_days"] >= sleep_days): continue
        rows.append(d)
    if sleep_days:
        rows.sort(key=lambda r: (-(r["idle_days"] or 0), r["name"].lower()))
    else:
        rows.sort(key=lambda r: r["name"].lower())
    try: page = max(1, int(request.args.get("page", "1")))
    except ValueError: page = 1
    per = 50
    pages = max(1, (len(rows) + per - 1) // per)
    if page > pages: page = pages
    rows = rows[(page - 1) * per: page * per]
    return render("clients", rows=rows, reg=reg, q=q, sleep=sleep_days, page=page, pages=pages, per=per)

def find_client_dupe(phone="", email="", exclude=None):
    """Похожий клиент по телефону или почте (защита от дублей)."""
    phone = re.sub(r"\D", "", phone or "")
    email = (email or "").strip().lower()
    for c in db().execute("SELECT * FROM clients").fetchall():
        if exclude and c["id"] == exclude: continue
        if phone and re.sub(r"\D", "", c["phone"] or "") == phone: return c
        if email and (c["email"] or "").strip().lower() == email: return c
    return None

@app.route("/clients/add", methods=["POST"])
@manager_only
def client_add():
    f = request.form; name = f.get("name", "").strip()
    if not name: flash("Укажите имя клиента"); return redirect(url_for("clients"))
    dupe = find_client_dupe(f.get("phone", ""), f.get("email", ""))
    if dupe and not f.get("force"):
        flash(f"Похоже, такой клиент уже есть: «{dupe['name']}» (№{dupe['id']}). Откройте его карточку или подтвердите создание.")
        return redirect(url_for("clients", dupe=dupe["id"], name=name, phone=f.get("phone", "")))
    c = create_client(name, f.get("phone", "").strip(), f.get("email", "").strip(),
                      f.get("notes", "").strip(), 1 if f.get("regular") else 0,
                      f.get("telegram", "").strip(), f.get("whatsapp", "").strip())
    save_photo(c, request.files.get("photo")); flash(f"Клиент «{name}» добавлен")
    return redirect(url_for("client", cid=c["id"]))

@app.route("/client/<int:cid>")
@manager_only
def client(cid):
    clean_photos()
    c = get_client(cid)
    orders = db().execute("SELECT * FROM orders WHERE client_id=? ORDER BY id DESC", (cid,)).fetchall()
    portal_url = url_for("client_portal", token=ensure_portal_token(cid), _external=True) if request.args.get("portal") else None
    paid = float(db().execute("SELECT COALESCE(SUM(p.amount),0) FROM payments p JOIN orders o ON o.id=p.order_id "
                              "WHERE o.client_id=?", (cid,)).fetchone()[0] or 0)
    amount = sum(float(o["amount"] or 0) for o in orders)
    active = [o for o in orders if not o["archived"]]
    try:
        last_days = ((date.today() - datetime.strptime(orders[-1]["created"], "%d.%m.%Y %H:%M").date()).days
                     if orders else 0)
    except (TypeError, ValueError):
        last_days = 0
    stats = {"count": len(orders), "amount": amount, "paid": paid, "debt": amount - paid,
             "avg": (amount / len(active)) if active else 0,
             "last": orders[0]["created"] if orders else "", "days": last_days}
    # история клиента одним списком: заказы, оплаты, письма (п.11)
    pays = db().execute("SELECT p.*, o.title otitle FROM payments p JOIN orders o ON o.id=p.order_id "
                        "WHERE o.client_id=? ORDER BY p.id DESC LIMIT 50", (cid,)).fetchall()
    outbox = db().execute("SELECT * FROM client_outbox WHERE client_id=? ORDER BY id DESC LIMIT 50", (cid,)).fetchall()
    events = []
    for o in orders:
        events.append((o["created_iso"] or o["updated_at"] or "", f"Заказ №{o['id']} «{o['title']}» — {o['status']}",
                       url_for("order", oid=o["id"])))
    for p in pays:
        events.append((p["created"] or "", f"Оплата {money(p['amount'])} по заказу №{p['order_id']}",
                       url_for("order", oid=p["order_id"])))
    for m in outbox:
        events.append((m["created"] or "", f"Письмо клиенту ({m['event'] or 'сообщение'}): {m['status']}",
                       url_for("order", oid=m["order_id"]) if m["order_id"] else ""))
    events.sort(key=lambda x: x[0] or "", reverse=True)
    msgs = db().execute("SELECT m.*, o.title otitle FROM messages m JOIN orders o ON o.id=m.order_id "
                        "WHERE o.client_id=? ORDER BY m.id DESC LIMIT 100", (cid,)).fetchall()
    for m in msgs:
        who = "клиент" if m["author_type"] == "client" else (m["author_name"] or "менеджер")
        events.append((m["created"] or "", f"Сообщение ({who}) по заказу №{m['order_id']}: {m['text'][:80]}",
                       url_for("order", oid=m["order_id"])))
    events.sort(key=lambda x: _feed_key(x[0]), reverse=True)
    merge_targets = [x for x in all_clients() if x["id"] != cid]
    return render("client", c=c, orders=orders, portal_url=portal_url, stats=stats,
                  timeline=events[:60], ltv=paid, repeat=len(orders) >= 2, merge_targets=merge_targets,
                  rec_from=date.today().replace(month=1, day=1).isoformat())

@app.route("/client/<int:cid>/edit", methods=["POST"])
@manager_only
def client_edit(cid):
    c = get_client(cid); f = request.form; name = f.get("name", "").strip() or c["name"]
    dupe = find_client_dupe(f.get("phone", ""), f.get("email", ""), exclude=cid)
    if dupe: flash(f"Внимание: телефон или e-mail совпадает с клиентом «{dupe['name']}» (№{dupe['id']})")
    db().execute("UPDATE clients SET name=?,phone=?,email=?,notes=?,regular=?,telegram=?,whatsapp=? WHERE id=?",
        (name, f.get("phone", "").strip(), f.get("email", "").strip(), f.get("notes", "").strip(),
         1 if f.get("regular") else 0, f.get("telegram", "").strip(), f.get("whatsapp", "").strip(), cid))
    db().execute("UPDATE orders SET client=? WHERE client_id=?", (name, cid)); db().commit()
    if f.get("remove_photo") and c["photo"]:
        (client_dir(c) / c["photo"]).unlink(missing_ok=True)
        db().execute("UPDATE clients SET photo=NULL WHERE id=?", (cid,)); db().commit()
    save_photo(get_client(cid), request.files.get("photo"))
    flash("Сохранено"); return redirect(url_for("client", cid=cid))

def phone_digits(v):
    """Цифры номера в международном виде: 8XXXXXXXXXX -> 7XXXXXXXXXX, 10 цифр -> 7 + цифры."""
    d = re.sub(r"\D", "", v or "")
    if len(d) == 11 and d.startswith("8"): return "7" + d[1:]
    if len(d) == 10: return "7" + d
    return d

@app.route("/client/<int:cid>/merge", methods=["POST"])
@manager_only
def client_merge(cid):
    """Объединить дубль: заказы, письма, шаблоны и контакты переходят к другому клиенту."""
    c = get_client(cid)
    try: tid = int(request.form.get("target") or 0)
    except (TypeError, ValueError): tid = 0
    if not tid or tid == cid:
        flash("Выберите клиента, с которым объединить")
        return redirect(url_for("client", cid=cid))
    t = get_client(tid)
    src_dir = client_dir(c)
    n = db().execute("SELECT COUNT(*) FROM orders WHERE client_id=?", (cid,)).fetchone()[0]
    moved_photo = ""
    if not t["photo"] and c["photo"]:
        src = client_dir(c) / c["photo"]
        if src.is_file():
            dst_dir = client_dir(t); dst_dir.mkdir(parents=True, exist_ok=True)
            dst = dst_dir / f"photo_{cid}{src.suffix.lower()}"
            try:
                shutil.copy2(src, dst); moved_photo = dst.name
            except OSError:
                moved_photo = ""
    portal = t["portal_token"] or c["portal_token"] or None
    db().execute("UPDATE orders SET client_id=?, client=? WHERE client_id=?", (tid, t["name"], cid))
    db().execute("UPDATE client_outbox SET client_id=? WHERE client_id=?", (tid, cid))
    db().execute("UPDATE order_templates SET client_id=? WHERE client_id=?", (tid, cid))
    db().execute("UPDATE clients SET phone=?,email=?,telegram=?,whatsapp=?,notes=?,regular=?,portal_token=?,photo=COALESCE(photo,?) WHERE id=?",
                 (t["phone"] or c["phone"] or "", t["email"] or c["email"] or "",
                  t["telegram"] or c["telegram"] or "", t["whatsapp"] or c["whatsapp"] or "",
                  t["notes"] or c["notes"] or "", 1 if (t["regular"] or c["regular"]) else 0,
                  portal, moved_photo or None, tid))
    db().execute("DELETE FROM clients WHERE id=?", (cid,)); db().commit()
    shutil.rmtree(src_dir, ignore_errors=True)
    audit("merge", "client", tid, old=f"клиент №{cid} {c['name']}", new=f"клиент №{tid} {t['name']}",
          note=f"перенесено заказов: {n}")
    flash(f"Клиент «{c['name']}» объединён с «{t['name']}». Перенесено заказов: {n}")
    return redirect(url_for("client", cid=tid))

def chat_url(kind, v):
    """Ссылка на чат: WhatsApp - по номеру, Telegram - по @нику, номеру или ссылке."""
    v = (v or "").strip()
    if not v: return None
    if kind == "wa":
        d = phone_digits(v); return f"https://wa.me/{d}" if d else None
    if IS_URL(v): return v
    if re.fullmatch(r"\+?[\d\s()\-]{6,}", v): return "https://t.me/+" + phone_digits(v)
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
    if not c["photo"]:
        app.logger.warning("Фото клиента №%s: в БД запись есть, файл не указан", cid); abort(404)
    if not is_mgr() and not db().execute("SELECT 1 FROM orders WHERE client_id=? AND assignee_id=?",
                                         (cid, g.user["id"])).fetchone():
        app.logger.warning("Фото клиента №%s: нет доступа у пользователя №%s", cid, g.user["id"]); abort(403)
    p = (client_dir(c) / c["photo"]).resolve()
    if STORAGE_ROOT not in p.parents or not p.exists():
        app.logger.warning("Фото клиента №%s: файл %s не найден", cid, c["photo"]); abort(404)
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

def index_page_url(page_num=None, **over):
    args = {k: v for k, v in request.args.items() if k != "page" and v}
    args.update({k: v for k, v in over.items() if v})
    if page_num: args["page"] = page_num
    return url_for("index", **args)

@app.route("/")
def index():
    sync_all(4)
    status, q = request.args.get("status", ""), request.args.get("q", "").strip()
    ex, due = request.args.get("exec", ""), request.args.get("due", "")
    # сортировка запоминается в сессии, если пользователь отправил форму фильтров
    saved_view = session.get("index_view") or {}
    if "sort" in request.args:
        sort = request.args.get("sort", "new")
        if sort not in ("new", "old", "deadline", "status"): sort = "new"
        group = request.args.get("group") == "1"
        session["index_view"] = {"sort": sort, "group": group}
    else:
        sort = saved_view.get("sort", "new")
        if sort not in ("new", "old", "deadline", "status"): sort = "new"
        group = bool(saved_view.get("group"))
    client = request.args.get("client", "")
    hasf = request.args.get("has", "")
    dpre = (request.args.get("d") or "").strip()        # дата из календаря для нового заказа
    try: dpre = date.fromisoformat(dpre).isoformat()
    except ValueError: dpre = ""
    where, args = ("1=1", []) if can_view_all() else ("assignee_id=?", [g.user["id"]])
    counts = {r["status"]: r["n"] for r in db().execute(
        f"SELECT status, COUNT(*) n FROM orders WHERE archived=0 AND {where} GROUP BY status", args)}
    total = sum(counts.values())
    # SQL-фильтры по колонкам: меньше строк читается из базы
    fw, fa = [f"archived=0 AND {where}"], list(args)
    if status: fw.append("status=?"); fa.append(status)
    if ex == "none": fw.append("assignee_id IS NULL")
    elif ex:
        if str(ex).isdigit(): fw.append("assignee_id=?"); fa.append(int(ex))
        else: fw.append("1=0")
    if client:
        if str(client).isdigit(): fw.append("client_id=?"); fa.append(int(client))
        else: fw.append("1=0")
    fwhere = " AND ".join(fw)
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

    try: page = max(1, int(request.args.get("page", "1")))
    except ValueError: page = 1
    per = 50
    def _client_name(o):
        c = cmap.get(o["client_id"])
        return ((c["name"] if c else (o["client"] or "")) or "").lower()
    simple = not (q or due or hasf or group)
    if simple:
        # Частый случай: сортировка и страница целиком в SQL
        order_sql = {
            "old": "id ASC",
            "deadline": "COALESCE(NULLIF(deadline,''),'9999-12-31') ASC, id DESC",
            "status": "CASE status " + " ".join(f"WHEN '{s}' THEN {i}" for i, s in enumerate(STATUSES)) + " ELSE 99 END, id DESC",
        }.get(sort, "id DESC")
        cnt = db().execute(f"SELECT COUNT(*) FROM orders WHERE {fwhere}", fa).fetchone()[0]
        pages = max(1, (cnt + per - 1) // per)
        if page > pages: page = pages
        orders = db().execute(f"SELECT * FROM orders WHERE {fwhere} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                              fa + [per, (page - 1) * per]).fetchall()
    else:
        allo = db().execute(f"SELECT * FROM orders WHERE {fwhere} ORDER BY id DESC", fa).fetchall()
        orders = [o for o in allo if match(o)]
        def _sort_key(o):
            if sort == "old": base = (o["id"],)
            elif sort == "deadline": base = (o["deadline"] or "9999-12-31", -o["id"])
            elif sort == "status": base = (STATUSES.index(o["status"]) if o["status"] in STATUSES else 99, -o["id"])
            else: base = (-o["id"],)
            return (_client_name(o), *base) if group else base
        orders.sort(key=_sort_key)
        pages = max(1, (len(orders) + per - 1) // per)
        if page > pages: page = pages
        orders = orders[(page - 1) * per: page * per]
    # сколько заказов у каждого клиента в текущей выборке (для заголовков групп)
    client_counts = {}
    for o in orders:
        client_counts[_client_name(o)] = client_counts.get(_client_name(o), 0) + 1
    alert_rows = db().execute(
        f"SELECT id, title, deadline, status, archived FROM orders "
        f"WHERE archived=0 AND {where} AND deadline IS NOT NULL AND deadline<>'' AND status<>'Выполнен'", args).fetchall()
    alerts = [(o, d) for o, d in ((o, due_info(o)) for o in alert_rows) if d]
    alerts.sort(key=lambda a: a[1][0] != "late")
    tcounts = {r["order_id"]: (r["open"], r["total"]) for r in db().execute(
        "SELECT order_id, SUM(status<>'Выполнена' AND status<>'Отменена') open, COUNT(*) total FROM tasks GROUP BY order_id")}
    names = {u["id"]: u["full_name"] for u in db().execute("SELECT id, full_name FROM users")}
    remote_upd = None
    if is_mgr():
        if not app.config.get("TESTING"): remote_update_check()
        remote_upd = update_notice()
    draft = session.pop("new_draft", None) or {}
    return render("index", remote_upd=remote_upd, orders=orders, counts=counts, total=total, alerts=alerts, nfiles=nfiles, draft=draft,
                  late_n=sum(1 for _, d in alerts if d[0] == "late"), names=names, statuses=STATUSES,
                  my_statuses=STATUSES if is_mgr() else (EXECUTOR_STATUSES if g.user["role"] == "executor" else []),
                  status=status, q=q, ex=ex, due=due, sort=sort, group=group, client=client, hasf=hasf, client_counts=client_counts, execs=executors() if is_mgr() else [],
                  regs={r["id"]: r["regular"] for r in db().execute("SELECT id, regular FROM clients")},
                  cmap=cmap, cls=all_clients() if is_mgr() else [],
                  last_orders=({r['client_id']: r for r in db().execute("SELECT o.* FROM orders o JOIN (SELECT client_id, MAX(id) AS mid FROM orders WHERE client_id IS NOT NULL GROUP BY client_id) t ON t.mid=o.id")} if is_mgr() else {}),
                  tcounts=tcounts, new_deadline=dpre, new_open=bool(dpre) or bool(draft) or request.args.get("new") == "1",
                  page=page, pages=pages, per=per, filters=user_filters(), purl=index_page_url,
                  saved_query=request.query_string.decode("utf-8", "ignore"),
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
    if not title:
        session["new_draft"] = {k: f.get(k, "") for k in (
            "title", "client_id", "new_client", "new_phone", "new_regular",
            "assignee", "source", "deadline", "description")}
        flash("Укажите название заказа — остальные поля сохранены")
        return redirect(url_for("index") + "?new=1")
    aid = int(f["assignee"]) if f.get("assignee", "").isdigit() else None
    cid = int(f["client_id"]) if f.get("client_id", "").isdigit() else None
    newname = f.get("new_client", "").strip()
    if cid is None and newname:
        cl = create_client(newname, f.get("new_phone", "").strip(), regular=1 if f.get("new_regular") else 0)
        save_photo(cl, request.files.get("new_photo")); cid = cl["id"]
    cname = get_client(cid)["name"] if cid else ""
    cur = db().execute(
        "INSERT INTO orders(title,client,client_id,description,deadline,created,created_iso,assignee_id,source,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (title, cname, cid, f.get("description", "").strip(), f.get("deadline", ""), now(), iso_now(), aid,
         (f.get("source") or "").strip() if f.get("source") in ORDER_SOURCES else "", iso_now()))
    oid = cur.lastrowid
    try:
        folder = init_order_folder(oid, title)
    except OSError as e:
        flash(f"Не удалось создать папку заказа: {e}"); return redirect(url_for("order", oid=oid))
    o = get_order(oid)
    save_uploads(o, "material", request.files.getlist("files"))
    search_index_order(o)
    flash(f"Заказ №{oid} создан, папка: {folder}")
    return redirect(url_for("order", oid=oid))

def _feed_key(s):
    """Ключ сортировки для двух форматов времени в истории общения."""
    s = (s or "").strip()
    for fmt, n in (("%d.%m.%Y %H:%M", 16), ("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16)):
        try: return datetime.strptime(s[:n], fmt)
        except (TypeError, ValueError): pass
    return datetime.min

def comm_feed(msgs, outbox):
    """Одна лента: сообщения клиента и отправки из окна «Клиенту»."""
    items = []
    for m in msgs:
        items.append({"kind": "msg", "at": m["created"] or "", "sort": _feed_key(m["created"]),
                      "author": m["author_name"] or "", "author_type": m["author_type"], "text": m["text"] or ""})
    for m in outbox:
        label = CHANNEL_LABELS.get(m["channel"], m["channel"] or "")
        event = EVENT_LABELS.get(m["event"], m["event"] or "")
        items.append({"kind": "out", "at": m["created"] or "", "sort": _feed_key(m["created"]),
                      "label": f"{label}: {event}", "status": m["status"], "error": m["error"] or "",
                      "who": m["who"] or "", "text": m["body"] or ""})
    items.sort(key=lambda x: x["sort"])
    return items

@app.route("/order/<int:oid>")
def order(oid):
    o = get_order(oid)
    me = getattr(g, "user", None)
    if me and not can_view_all() and o["assignee_id"] != me["id"]: abort(403)
    sync_order(o)
    files = db().execute("SELECT * FROM files WHERE order_id=? ORDER BY id DESC", (oid,)).fetchall()
    ex = db().execute("SELECT full_name FROM users WHERE id=?", (o["assignee_id"],)).fetchone()
    _tasks = tasks_for(oid)
    msgs = db().execute("SELECT * FROM messages WHERE order_id=? ORDER BY id ASC", (oid,)).fetchall()
    outbox = db().execute("SELECT * FROM client_outbox WHERE order_id=? ORDER BY id DESC LIMIT 20", (oid,)).fetchall()
    feed = comm_feed(msgs, outbox)
    pt = ensure_pay_token(o)
    pt_row = db().execute("SELECT pay_token_at FROM orders WHERE id=?", (oid,)).fetchone()
    pay_until = pay_token_until(pt_row if pt_row else {})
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
                  costs=costs_for(oid), margin=order_margin(o), doc_statuses=DOC_STATUSES,
                  audit_rows=db().execute("SELECT * FROM audit WHERE entity='order' AND entity_id=? ORDER BY id DESC LIMIT 60", (oid,)).fetchall(),
                  outbox=outbox, feed=feed, msgs=msgs,
                  notify_texts=message_templates(o), notify_url=session.pop("notify_url", ""),
                  pay_url=pay_link_url(o, order_debt(o)), pay_token=pt,
                  pay_until=pay_until)

@app.route("/order/<int:oid>/edit", methods=["POST"])
@manager_only
def edit(oid):
    o = get_order(oid)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=oid))
    f = request.form
    aid = int(f["assignee"]) if f.get("assignee", "").isdigit() else None
    cid = int(f["client_id"]) if f.get("client_id", "").isdigit() else None
    cname = get_client(cid)["name"] if cid else ""
    try: repeat_days = max(0, int(f.get("repeat_days") or 0))
    except ValueError: repeat_days = 0
    new_status = f.get("status", "Новый")
    db().execute("UPDATE orders SET title=?,client=?,client_id=?,description=?,deadline=?,status=?,assignee_id=?,source=?,repeat_days=?,completed_at=CASE WHEN ?='Выполнен' THEN COALESCE(completed_at,?) ELSE NULL END WHERE id=?",
        (f["title"].strip() or "Без названия", cname, cid, f.get("description", ""),
         f.get("deadline", ""), new_status, aid,
         (f.get("source") or "").strip() if f.get("source") in ORDER_SOURCES else "", repeat_days,
         new_status, iso_now(), oid))
    touch(oid)
    new_o = get_order(oid)
    # журнал: каждое изменённое поле отдельной записью
    def _uname(uid):
        if not uid: return "—"
        r = db().execute("SELECT full_name FROM users WHERE id=?", (uid,)).fetchone()
        return r["full_name"] if r else f"№{uid}"
    if new_o["title"] != o["title"]:
        audit("edit", "order", oid, o["title"], new_o["title"], note="название")
    if (new_o["deadline"] or "") != (o["deadline"] or ""):
        audit("edit", "order", oid, o["deadline"] or "—", new_o["deadline"] or "—", note="срок")
    if (new_o["assignee_id"] or None) != (o["assignee_id"] or None):
        audit("edit", "order", oid, _uname(o["assignee_id"]), _uname(new_o["assignee_id"]), note="исполнитель")
    if (new_o["client_id"] or None) != (o["client_id"] or None):
        old_cl = get_client(o["client_id"])["name"] if o["client_id"] else "—"
        new_cl = get_client(new_o["client_id"])["name"] if new_o["client_id"] else "—"
        audit("edit", "order", oid, old_cl, new_cl, note="клиент")
    if (new_o["description"] or "") != (o["description"] or ""):
        audit("edit", "order", oid, (o["description"] or "")[:200], (new_o["description"] or "")[:200], note="описание")
    if new_status != o["status"]:
        audit("status", "order", oid, o["status"], new_status)
        auto_notify_order(new_o, o["status"], new_status)
    search_index_order(new_o)
    flash("Сохранено"); return redirect(url_for("order", oid=oid))

@app.route("/order/<int:oid>/status", methods=["POST"])
def set_status(oid):
    o = get_order(oid); s = request.form.get("status")
    nxt = request.form.get("next", "")
    dest = nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("order", oid=oid)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(dest)
    allowed = STATUSES if is_mgr() else EXECUTOR_STATUSES
    if s not in allowed or (o["status"] == "Выполнен" and not is_mgr()): abort(403)
    db().execute("UPDATE orders SET status=?,updated_at=?,completed_at=CASE WHEN ?='Выполнен' THEN ? ELSE NULL END WHERE id=?",
                 (s, iso_now(), s, iso_now(), oid)); db().commit()
    audit("status", "order", oid, o["status"], s)
    auto_notify_order(get_order(oid), o["status"], s)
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
    return round(float(db().execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE order_id=?", (oid,)).fetchone()[0] or 0), 2)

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
    amount = parse_money(request.form.get("amount"), default=None)
    if amount is None: flash("Сумма должна быть числом"); return redirect(url_for("order", oid=oid))
    db().execute("UPDATE orders SET amount=? WHERE id=?", (amount, oid)); db().commit(); touch(oid)
    audit("amount", "order", oid, o["amount"], amount)
    flash("Стоимость заказа сохранена")
    return redirect(url_for("order", oid=oid))

@app.route("/order/<int:oid>/payment", methods=["POST"])
@manager_only
def order_payment(oid):
    o = get_order(oid)
    amount = parse_money(request.form.get("amount"), 0)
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
    if not rate_limit("annotate", 30, 600):
        return simple_page("Замечание", "<p>Слишком много замечаний. Попробуйте через несколько минут.</p>"), 429
    text = (request.form.get("text") or "").strip()[:1000]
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
    """Отправляет уведомление. Возвращает (сколько каналов сработало, список ошибок)."""
    ok, errors = 0, []
    token, chat = cfg("TELEGRAM_BOT_TOKEN", ""), cfg("TELEGRAM_CHAT_ID", "")
    if token and not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token.strip()):
        errors.append("Telegram: токен выглядит неверно (нужен вид 123456:ABC…)")
        token = ""
    chat_bad = False
    if chat and (chat.startswith("http") or "/" in chat):
        errors.append("Telegram: chat_id выглядит неверно (нужен number или @канал, а не ссылка)")
        chat, chat_bad = "", True
    if token and chat:
        try:
            from urllib.request import urlopen, Request
            from urllib.parse import urlencode
            data = urlencode({"chat_id": chat, "text": text}).encode()
            urlopen(Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data), timeout=15).read()
            ok += 1
        except Exception as e:
            errors.append("Telegram: " + str(e)[:200])
    elif token and not chat and not chat_bad:
        errors.append("Telegram: не указан chat_id")
    host, user = cfg("SMTP_HOST", ""), cfg("SMTP_USER", "")
    if host:
        try:
            import smtplib
            from email.mime.text import MIMEText
            from email.header import Header
            to = cfg("SMTP_TO", "")
            if not to: raise ValueError("не указан адрес «Кому»")
            msg = MIMEText(text, "plain", "utf-8")
            msg["Subject"] = Header("Панель заказов", "utf-8")
            msg["From"] = cfg("SMTP_FROM", "") or user
            msg["To"] = to
            port = int(cfg("SMTP_PORT", "465"))
            srv = smtplib.SMTP_SSL(host, port, timeout=20) if port == 465 else smtplib.SMTP(host, port, timeout=20)
            if user: srv.login(user, cfg("SMTP_PASS", ""))
            srv.send_message(msg); srv.quit()
            ok += 1
        except Exception as e:
            errors.append("Почта: " + str(e)[:200])
    return ok, errors

def toast_xml(title, text):
    """XML для всплывающего уведомления Windows."""
    esc = lambda s: _html.escape(str(s or ""), quote=True)
    return ("<toast><visual><binding template=\"ToastText02\">"
            f"<text id=\"1\">{esc(title)}</text><text id=\"2\">{esc(text)}</text>"
            "</binding></visual></toast>")

def _desktop_notify_worker(title, text):
    try:
        xml = toast_xml(title, text)
        ps = ("$ErrorActionPreference='SilentlyContinue';"
              "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
              "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
              "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
              f"$x.LoadXml('{xml}');"
              "$t = New-Object Windows.UI.Notifications.ToastNotification $x;"
              "$a = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
              "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($a).Show($t)")
        subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                       capture_output=True, timeout=15, creationflags=0x08000000)
    except Exception:
        pass

def desktop_notify(title, text):
    """Всплывающее уведомление Windows в фоне (настройка WINDOWS_NOTIFY=0 выключает)."""
    if os.name != "nt" or app.config.get("TESTING"): return
    if str(cfg("WINDOWS_NOTIFY", "1")).strip() == "0": return
    threading.Thread(target=_desktop_notify_worker, args=(title, str(text)[:300]), daemon=True).start()

_PUSH_SEEN = {}
_PUSH_LOCK = threading.Lock()

def push(text):
    """Внешнее уведомление в фоне, чтобы не тормозить запрос. Одинаковые тосты не повторяются минуту."""
    if cfg("TELEGRAM_BOT_TOKEN", "") or cfg("SMTP_HOST", ""):
        threading.Thread(target=notify_external, args=(text,), daemon=True).start()
    if str(cfg("WINDOWS_NOTIFY", "1")).strip() != "0":
        now_ts = time.monotonic()
        with _PUSH_LOCK:
            if now_ts - _PUSH_SEEN.get(text, -999) < 60: return
            _PUSH_SEEN[text] = now_ts
            if len(_PUSH_SEEN) > 200:
                for k, v in list(_PUSH_SEEN.items()):
                    if now_ts - v > 60: del _PUSH_SEEN[k]
        desktop_notify("Панель заказов", text)

def weekly_summary_text():
    """Короткая сводка для руководителя за последние 7 дней."""
    now = datetime.now()
    today = now.date()
    cut = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    iso_cut = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    new_n = db().execute(
        "SELECT COUNT(*) FROM orders WHERE archived=0 AND (COALESCE(created_iso,created)>=? OR substr(COALESCE(created_iso,created),1,10)>=?)",
        (cut, iso_cut)).fetchone()[0]
    done_n = db().execute(
        "SELECT COUNT(*) FROM orders WHERE archived=0 AND status='Выполнен' AND COALESCE(completed_at,updated_at,'')>=?",
        (cut,)).fetchone()[0]
    paid_week = float(db().execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE created>=?", (cut,)).fetchone()[0] or 0)
    debt_rows = db().execute(
        "SELECT o.amount, COALESCE(SUM(p.amount),0) paid FROM orders o "
        "LEFT JOIN payments p ON p.order_id=o.id WHERE o.archived=0 GROUP BY o.id").fetchall()
    total_debt = sum(max(0.0, float(r["amount"] or 0) - float(r["paid"] or 0)) for r in debt_rows)
    overdue = 0
    soon = 0
    for o in db().execute("SELECT deadline FROM orders WHERE archived=0 AND status NOT IN ('Выполнен','Отменён') "
                          "AND deadline IS NOT NULL AND deadline<>''").fetchall():
        try: d = (date.fromisoformat(o["deadline"]) - today).days
        except ValueError: continue
        if d < 0: overdue += 1
        elif d <= 7: soon += 1
    lines = ["📊 Сводка за неделю:",
             f"• Новых заказов: {new_n}",
             f"• Выполнено: {done_n}",
             f"• Оплачено: {money(paid_week)}",
             f"• Общий долг: {money(total_debt)}",
             f"• Просрочено: {overdue}",
             f"• Срок на этой неделе: {soon}"]
    return "\n".join(lines)

def reminder_loop():
    """Раз в час: напоминания о просроченных заказах и задачах (не чаще раза в день), сводка по понедельникам."""
    time.sleep(60)
    while True:
        try:
            with app.app_context():
                run_auto_repeats()
                auto_debt_reminders()
                if str(cfg("WEEKLY_SUMMARY", "1")).strip() != "0" and datetime.now().weekday() == 0:
                    y, w, _ = date.today().isocalendar()
                    wk = f"weekly_summary:{y}-W{w:02d}"
                    if kv_get(wk, "") != "1":
                        push(weekly_summary_text())
                        kv_set(wk, "1")
                key = "reminded:" + date.today().isoformat()
                if kv_get(key, "") != "1":
                    lines = []
                    for o in db().execute("SELECT * FROM orders WHERE archived=0 AND status<>'Выполнен'").fetchall():
                        if o["deadline"]:
                            try:
                                delta = (date.fromisoformat(o["deadline"]) - date.today()).days
                                if delta < 0:
                                    lines.append(f"• заказ №{o['id']} «{o['title']}» — просрочен, срок {fmt_date(o['deadline'])}")
                                elif delta <= 3:
                                    lines.append(f"• заказ №{o['id']} «{o['title']}» — срок через {delta} дн. ({fmt_date(o['deadline'])})")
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
                                lines.append(f"• задача «{t['title']}» (заказ №{t['order_id']}) — срок {fmt_date(t['due'])}")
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
    return render("trash", trash_html=body)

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
        price = parse_money(request.form.get("price"), 0)
        if name:
            db().execute("INSERT INTO services(name,price,unit) VALUES(?,?,?)", (name, price, request.form.get("unit", "шт"))); db().commit()
            flash("Услуга добавлена")
        return redirect(url_for("services_page"))
    rows = db().execute("SELECT * FROM services ORDER BY id").fetchall()
    body = ("<form method='post' class='row'><input name='name' placeholder='Название услуги' required>"
            "<input name='price' placeholder='Цена' style='max-width:120px'><input name='unit' value='шт' style='max-width:80px'><button>Добавить</button></form>"
            "<p class='mute'>Название, цену и единицу можно менять прямо в таблице. Нажмите «Сохранить» в строке.</p>"
            "<table><tr><th>Услуга</th><th>Цена</th><th>Ед.</th><th>Действия</th></tr>")
    for r in rows:
        fid = f"svc{r['id']}"
        price = f"{float(r['price'] or 0):g}"
        body += (f"<tr><td><input form='{fid}' name='name' value=\"{_html.escape(r['name'])}\" required style='min-width:220px'></td>"
                 f"<td><input form='{fid}' name='price' value=\"{price}\" inputmode='decimal' style='max-width:120px'></td>"
                 f"<td><input form='{fid}' name='unit' value=\"{_html.escape(r['unit'] or 'шт')}\" style='max-width:80px'></td>"
                 f"<td style='white-space:nowrap'><form id='{fid}' method='post' action='{url_for('service_edit', sid=r['id'])}' style='display:inline'><button>Сохранить</button></form> "
                 f"<form method='post' action='{url_for('service_delete', sid=r['id'])}' style='display:inline' onsubmit=\"return confirm('Удалить услугу?')\"><button class='ghost' title='Удалить'>✕</button></form></td></tr>")
    body += "</table>"
    return render("services", services_html=body)

@app.route("/service/<int:sid>/edit", methods=["POST"])
@manager_only
def service_edit(sid):
    """Меняет название, цену и единицу услуги. Новые цены сразу видны в КП."""
    db().execute("SELECT 1 FROM services WHERE id=?", (sid,)).fetchone() or abort(404)
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Название услуги не может быть пустым"); return redirect(url_for("services_page"))
    price = parse_money(request.form.get("price"), 0)
    unit = (request.form.get("unit") or "шт").strip()[:20] or "шт"
    db().execute("UPDATE services SET name=?, price=?, unit=? WHERE id=?", (name, price, unit, sid)); db().commit()
    flash(f"Услуга «{name}» сохранена")
    return redirect(url_for("services_page"))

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
    services = db().execute("SELECT * FROM services WHERE active=1 ORDER BY id").fetchall()
    number = quote_number(o)
    items, base, total, disc = quote_totals(o)
    st = o["quote_status"] or "Черновик"
    e = _html.escape
    kind = o["quote_kind"] or "КП"
    doc_title = "Счёт на оплату" if kind == "Счёт" else "Коммерческое предложение"
    client_name = cl["name"] if cl else (o["client"] or "—")
    sent = f"<span class='mute'> · отправлено {e(o['quote_sent'])}</span>" if o["quote_sent"] else ""

    body = (f"<div class='tabs'><a class='tab' href='{url_for('order', oid=oid)}'>← К заказу №{oid}</a>"
            f"<a class='tab on' href='{url_for('quote_page', oid=oid)}'>{e(kind)}</a></div>"
            "<div class='grid one'>"
            "<div class='box'>"
            f"<div class='fhead'><h2>{doc_title} № {e(number)}</h2>"
            f"<span class='st'>{e(st)}</span>{sent}"
            f"<div class='ftools'><a class='tab' href='{url_for('quote_doc', oid=oid)}'>Открыть документ (печать / PDF)</a>"
            f"<a class='tab' href='{url_for('quote_pdf', oid=oid)}'>Скачать PDF</a></div></div>"
            "<p>"
            + (f"<a href='{url_for('client', cid=cl['id'])}'>{e(client_name)}</a>" if cl else e(client_name))
            + f" · заказ №{o['id']}: {e(o['title'] or '—')}</p>"
            f"<p class='mute'>Срок: {e(o['deadline'] or '—')} · статус заказа: {e(o['status'])}</p>"
            "<div class='kpi'>"
            f"<div><span>Позиций</span><b>{len(items)}</b></div>"
            f"<div><span>Сумма позиций</span><b>{money(base)}</b></div>"
            f"<div><span>Скидка</span><b>{disc:g}%</b></div>"
            f"<div><span>Итого</span><b>{money(total)}</b></div>"
            "</div></div>"
            "<div class='box'><h2>Позиции</h2>")
    if items:
        body += "<div class='th-wrap'><table><tr><th>Позиция</th><th>Кол-во</th><th>Цена</th><th>Сумма</th><th></th></tr>"
        for i in items:
            s = float(i["qty"] or 0) * float(i["price"] or 0)
            body += (f"<tr><td>{e(i['name'])}</td><td>{float(i['qty'] or 0):g}</td><td>{money(i['price'])}</td><td>{money(s)}</td>"
                     f"<td><form method='post' action='{url_for('quote_item_delete', iid=i['id'])}' style='margin:0' onsubmit=\"return confirm('Удалить позицию?')\">"
                     "<button class='ghost' title='Удалить'>✕</button></form></td></tr>")
        body += (f"<tr><th colspan='3'>Сумма позиций</th><td colspan='2'>{money(base)}</td></tr>")
        if disc:
            body += f"<tr><th colspan='3'>Скидка {disc:g}%</th><td colspan='2'>−{money(base - total)}</td></tr>"
        body += f"<tr><th colspan='3'>Итого</th><td colspan='2'><b>{money(total)}</b></td></tr></table></div>"
    else:
        body += "<p class='empty'>Позиций пока нет. Добавьте услугу из списка ниже.</p>"
    body += (f"<form method='post' action='{url_for('quote_item_add', oid=oid)}' class='row' style='margin-top:12px'>"
             "<select name='service_id' aria-label='Услуга'>"
             + "".join(f"<option value='{s['id']}'>{e(s['name'])} — {money(s['price'])}</option>" for s in services)
             + "</select><input name='qty' value='1' inputmode='decimal' aria-label='Кол-во' style='max-width:110px'>"
             "<button style='flex:none'>Добавить позицию</button></form></div>"
             "<div class='box'><h2>Настройки документа</h2>"
             f"<form method='post' action='{url_for('quote_settings', oid=oid)}' class='row'>"
             "<select name='kind' aria-label='Тип документа'><option>КП</option>"
             + ("<option selected>Счёт</option>" if kind == "Счёт" else "<option>Счёт</option>") + "</select>"
             f"<input name='discount' value='{disc:g}' placeholder='Скидка, %' inputmode='decimal' aria-label='Скидка, %' style='max-width:130px'>"
             "<select name='status' aria-label='Статус документа'>"
             + "".join(f"<option{' selected' if s == st else ''}>{s}</option>" for s in DOC_STATUSES)
             + "</select><button style='flex:none'>Сохранить</button></form>"
             "<p class='mute' style='margin-bottom:0'>Номер присваивается один раз и не меняется. Реквизиты — в Настройках.</p></div>"
             "<div class='tabs'>"
             f"<form method='post' action='{url_for('order_finance', oid=oid)}' style='margin:0'><input type='hidden' name='amount' value='{total:.2f}'>"
             f"<button>Записать сумму {money(total)} в заказ</button></form>"
             f"<a class='tab' href='{url_for('order', oid=oid)}#msg'>Отправить клиенту</a>"
             "</div></div>")
    return render("quote", oid=oid, quote_html=body)

@app.route("/order/<int:oid>/quote/add", methods=["POST"])
@manager_only
def quote_item_add(oid):
    get_order(oid)
    sid = request.form.get("service_id", "")
    s = db().execute("SELECT * FROM services WHERE id=?", (int(sid),)).fetchone() if sid.isdigit() else None
    if not s: flash("Выберите услугу"); return redirect(url_for("quote_page", oid=oid))
    qty = max(0.01, parse_money(request.form.get("qty"), 1))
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
        if (request.form.get("website") or "").strip():       # ловушка для ботов
            return simple_page("Заявка отправлена", "<p>Спасибо! Заявка принята.</p>")
        try: age = time.time() - float(request.form.get("t") or 0)
        except ValueError: age = 0
        if 0 < age < 2:
            flash("Форма отправлена слишком быстро. Проверьте поля и повторите.")
            return redirect(url_for("brief_page"))
        if not rate_limit("brief", 5, 3600):
            return simple_page("Заявка", "<p>Слишком много заявок с этого адреса. Попробуйте через час или напишите нам напрямую.</p>")
        f = request.form
        name = (f.get("name") or "").strip()
        title = (f.get("title") or "").strip()
        contact = (f.get("contact") or "").strip()
        desc = (f.get("description") or "").strip()
        if not name or not title or not contact:
            flash("Заполните имя, контакт и задачу")
            return redirect(url_for("brief_page"))
        deadline = (f.get("deadline") or "").strip()
        oid = intake_create(name, contact, title, desc, deadline, source="Заявка с сайта")
        return simple_page("Заявка отправлена", f"<p>Спасибо! Заявка №{oid} принята, мы свяжемся с вами.</p><p><a href='{url_for('brief_page')}'>Отправить ещё одну</a></p>")
    body = (f"<form method='post'><input type='hidden' name='t' value='{int(time.time())}'>"
            "<input name='website' tabindex='-1' autocomplete='off' aria-hidden='true' "
            "style='position:absolute;left:-9999px;width:1px;height:1px;opacity:0'>"
            "<label>Ваше имя / компания</label><input name='name' required>"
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
def _ics_escape(v):
    return (str(v or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r", "").replace("\n", "\\n"))

def _ics_fold(line):
    """Перенос длинных строк по 73 байтам, не разрывая русские буквы."""
    b, parts = line.encode("utf-8"), []
    while len(b) > 73:
        cut = 73
        while cut > 0 and (b[cut] & 0xC0) == 0x80: cut -= 1
        parts.append(b[:cut].decode("utf-8")); b = b[cut:]
    parts.append(b.decode("utf-8"))
    return "\r\n ".join(parts)

def _cal_scope(mgr, ex):
    """Условия выборки календаря с учётом роли и фильтра по исполнителю."""
    where, args = ["archived=0"], []
    twhere, targs = ["t.due IS NOT NULL", "t.due<>''", "t.status NOT IN ('Выполнена','Отменена')"], []
    if not mgr:
        where.append("assignee_id=?"); args.append(g.user["id"])
        twhere.append("(t.assignee_id=? OR t.created_by=?)"); targs += [g.user["id"], g.user["id"]]
    elif ex == "none":
        where.append("assignee_id IS NULL"); twhere.append("t.assignee_id IS NULL")
    elif ex.isdigit():
        where.append("assignee_id=?"); args.append(int(ex))
        twhere.append("t.assignee_id=?"); targs.append(int(ex))
    rows = db().execute(f"SELECT * FROM orders WHERE {' AND '.join(where)} AND deadline IS NOT NULL AND deadline<>''", args).fetchall()
    tasks = db().execute("SELECT t.*, o.title AS order_title, o.archived AS order_archived, u.full_name AS assignee_name "
                         "FROM tasks t LEFT JOIN orders o ON o.id=t.order_id LEFT JOIN users u ON u.id=t.assignee_id "
                         "WHERE " + " AND ".join(twhere), targs).fetchall()
    return rows, [t for t in tasks if not t["order_archived"]]

@app.route("/calendar")
def calendar_page():
    mgr = can_view_all()
    mon = request.args.get("m") or date.today().strftime("%Y-%m")
    try: first = datetime.strptime(mon + "-01", "%Y-%m-%d").date()
    except ValueError: first = date.today().replace(day=1); mon = first.strftime("%Y-%m")
    nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    prev_m = (first - timedelta(days=1)).replace(day=1)
    kind = request.args.get("kind") if request.args.get("kind") in ("orders", "tasks") else ""
    ex = (request.args.get("assignee") or "").strip() if is_mgr() else ""
    rows, tasks = _cal_scope(mgr, ex)
    by_day, tby_day = {}, {}
    for o in rows:
        try: d = date.fromisoformat(o["deadline"])
        except (TypeError, ValueError): continue
        if d.year == first.year and d.month == first.month: by_day.setdefault(d.day, []).append(o)
    for t in tasks:
        try: d = date.fromisoformat(t["due"])
        except (TypeError, ValueError): continue
        if d.year == first.year and d.month == first.month: tby_day.setdefault(d.day, []).append(t)
    names = {u["id"]: u["full_name"] for u in db().execute("SELECT id, full_name FROM users")}
    start_pad = (first.weekday()) % 7
    total_days = (nxt - first).days
    cells = [""] * start_pad + [str(i) for i in range(1, total_days + 1)]
    while len(cells) % 7: cells.append("")
    today = date.today()
    flt = {k: v for k, v in (("kind", kind), ("assignee", ex)) if v}
    def link(**kw): return url_for("calendar_page", **{**flt, **kw})
    body = (f"<div class='calhead'><h2>Календарь сроков</h2>"
            f"<a class='calnav' href='{link(m=prev_m.strftime('%Y-%m'))}'>‹ {prev_m.strftime('%m.%Y')}</a>"
            f"<span class='calmon'>{first.strftime('%m.%Y')}</span>"
            f"<a class='calnav' href='{link(m=nxt.strftime('%Y-%m'))}'>{nxt.strftime('%m.%Y')} ›</a>"
            f"<a class='calnav caltoday' href='{url_for('calendar_page')}'>Сегодня</a>"
            f"<a class='calnav' href='{url_for('calendar_ics', m=mon, **flt)}' title='Скачать календарь в Outlook или Google Календарь'>⬇ .ics</a></div>")
    body += ("<form method='get' class='calfilters'><select name='kind' aria-label='Что показывать'>"
             f"<option value='' {'selected' if not kind else ''}>Заказы и задачи</option>"
             f"<option value='orders' {'selected' if kind == 'orders' else ''}>Только заказы</option>"
             f"<option value='tasks' {'selected' if kind == 'tasks' else ''}>Только задачи</option></select>")
    if is_mgr():
        body += ("<select name='assignee' aria-label='Исполнитель'><option value=''>Все исполнители</option>"
                 f"<option value='none' {'selected' if ex == 'none' else ''}>Без исполнителя</option>"
                 + "".join(f"<option value='{u['id']}' {'selected' if ex == str(u['id']) else ''}>{_html.escape(u['full_name'])}</option>"
                           for u in db().execute("SELECT id, full_name FROM users ORDER BY full_name"))
                 + "</select>")
    body += f"<input type='hidden' name='m' value='{mon}'><button>Показать</button>"
    if flt: body += f"<a href='{url_for('calendar_page', m=mon)}'>Сбросить</a>"
    body += "</form>"
    n_ord = sum(len(v) for v in by_day.values())
    n_late = sum(1 for d, lst in list(by_day.items()) + list(tby_day.items()) for it in lst
                 if date(first.year, first.month, d) < today and it["status"] != "Выполнен")
    body += (f"<p class='calstats'>Сроков: {n_ord} · задач: {sum(len(v) for v in tby_day.values())}"
             f" · просрочено: {n_late}</p>")
    body += ("<div class='calwrap'><table class='cal'><tr>" + "".join(f"<th>{d}</th>" for d in ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")) + "</tr><tr>")
    for i, cell in enumerate(cells):
        if i and i % 7 == 0: body += "</tr><tr>"
        if not cell: body += "<td class='empty'></td>"; continue
        cell_date = date(first.year, first.month, int(cell))
        items = ""
        if kind != "tasks":
            for o in by_day.get(int(cell), []):
                late = cell_date < today and o["status"] != "Выполнен"
                items += (f"<a class='ev{' late' if late else ''}' href='{url_for('order', oid=o['id'])}'>"
                          f"<em class='evn'>№{o['id']}</em>{_html.escape(o['title'])}"
                          + (f"<span>{_html.escape(names.get(o['assignee_id'], ''))}</span>" if o['assignee_id'] else "") + "</a>")
        if kind != "orders":
            for t in tby_day.get(int(cell), []):
                items += (f"<a class='tk{' late' if cell_date < today else ''}' href='{url_for('order', oid=t['order_id'])}#sec-tasks'"
                          f" title='Задача по заказу №{t['order_id']}'>"
                          f"<em class='evn'>☑ №{t['order_id']}</em>{_html.escape(t['title'])}</a>")
        add = (f"<a class='cal-add' href='{url_for('index', d=cell_date.isoformat())}'"
               f" title='Новый заказ на {cell_date.strftime('%d.%m.%Y')}'>+</a>") if is_mgr() else ""
        body += (f"<td{(' class=today' if cell_date == today else '')}"
                 f"><div class='cal-d'><b>{cell}</b>{add}</div>{items}</td>")
    body += "</tr></table></div>"
    load = {}
    for o in rows:
        if o["assignee_id"]: load[o["assignee_id"]] = load.get(o["assignee_id"], 0) + 1
    for t in tasks:
        if t["assignee_id"]: load[t["assignee_id"]] = load.get(t["assignee_id"], 0) + 1
    body += "<div class='calwrap cal-load'><h2>Загрузка исполнителей</h2>"
    if load:
        body += "<div class='loadrow'>" + "".join(f"<span class='loadchip'>{_html.escape(names.get(k, str(k)))}<i class='badge ok'>{v}</i></span>" for k, v in sorted(load.items(), key=lambda x: -x[1])) + "</div>"
    else:
        body += "<p class='mute' style='margin:0'>Сроков и задач с исполнителями нет.</p>"
    body += "</div>"
    return render("calendar", cal_html=body)

@app.route("/calendar.ics")
def calendar_ics():
    mon = (request.args.get("m") or "").strip()
    rng = None
    if mon:
        try:
            f0 = datetime.strptime(mon + "-01", "%Y-%m-%d").date()
            rng = (f0, (f0.replace(day=28) + timedelta(days=4)).replace(day=1))
        except ValueError: rng = None
    kind = request.args.get("kind") if request.args.get("kind") in ("orders", "tasks") else ""
    ex = (request.args.get("assignee") or "").strip() if is_mgr() else ""
    rows, tasks = _cal_scope(can_view_all(), ex)
    events = []
    def inside(d): return not rng or (rng[0] <= d < rng[1])
    if kind != "tasks":
        for o in rows:
            try: d = date.fromisoformat(o["deadline"])
            except (TypeError, ValueError): continue
            if not inside(d): continue
            events.append((d, f"Срок: {o['title']}",
                           f"Заказ №{o['id']} · {o['status']}" + (f" · {o['client']}" if o["client"] else ""),
                           f"order-{o['id']}"))
    if kind != "orders":
        for t in tasks:
            try: d = date.fromisoformat(t["due"])
            except (TypeError, ValueError): continue
            if not inside(d): continue
            events.append((d, f"Задача: {t['title']}",
                           f"Заказ №{t['order_id']}" + (f" · {t['order_title']}" if t["order_title"] else ""),
                           f"task-{t['id']}"))
    events.sort(key=lambda e: e[0])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//OrdersPanel//Calendar//RU",
             "CALSCALE:GREGORIAN", "X-WR-CALNAME:Панель заказов"]
    for d, summary, desc, uid in events:
        lines += ["BEGIN:VEVENT", f"UID:{uid}@orders-panel", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{d.strftime('%Y%m%d')}",
                  f"DTEND;VALUE=DATE:{(d + timedelta(days=1)).strftime('%Y%m%d')}",
                  f"SUMMARY:{_ics_escape(summary)}", f"DESCRIPTION:{_ics_escape(desc)}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    ics = "\r\n".join(_ics_fold(l) for l in lines) + "\r\n"
    return Response(ics, mimetype="text/calendar",
                    headers={"Content-Disposition": "attachment; filename=orders-calendar.ics"})

# --- отчёты и экспорт ---
def _period_args():
    """Период отчёта из адреса: по умолчанию с 1 января по сегодня."""
    today = date.today()
    dfrom = request.args.get("from") or today.replace(month=1, day=1).isoformat()
    dto = request.args.get("to") or today.isoformat()
    try: dfrom = date.fromisoformat(dfrom[:10]).isoformat()
    except ValueError: dfrom = today.replace(month=1, day=1).isoformat()
    try: dto = date.fromisoformat(dto[:10]).isoformat()
    except ValueError: dto = today.isoformat()
    if dfrom > dto: dfrom, dto = dto, dfrom
    return dfrom, dto

@app.route("/reports")
@manager_only
def reports_page():
    dfrom, dto = _period_args()
    pay = db().execute("SELECT COALESCE(SUM(amount),0) s, COUNT(*) n FROM payments "
                       "WHERE date(created) BETWEEN date(?) AND date(?)", (dfrom, dto)).fetchone()
    new_orders = db().execute("SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM orders WHERE archived=0 "
                              "AND date(COALESCE(NULLIF(created_iso,''), updated_at)) BETWEEN date(?) AND date(?)",
                              (dfrom, dto)).fetchone()
    total_paid = float(pay["s"] or 0)
    period_sum = float(new_orders["s"] or 0)
    period_n = int(new_orders["n"] or 0)
    avg_check = period_sum / period_n if period_n else 0
    # долг и его возраст — одним запросом, без обхода заказов по одному
    debt_rows = db().execute(
        "SELECT o.id, o.title, o.deadline, o.created_iso, o.amount, COALESCE(p.s,0) paid FROM orders o "
        "LEFT JOIN (SELECT order_id, SUM(amount) s FROM payments GROUP BY order_id) p ON p.order_id=o.id "
        "WHERE o.archived=0 AND o.amount>COALESCE(p.s,0)").fetchall()
    debt = sum(float(r["amount"] or 0) - float(r["paid"] or 0) for r in debt_rows)
    buckets = [("0–30 дней", 0.0), ("31–60 дней", 0.0), ("61–90 дней", 0.0), ("больше 90", 0.0)]
    for r in debt_rows:
        base = (r["deadline"] or r["created_iso"] or "")[:10]
        try: age = max(0, (date.today() - date.fromisoformat(base)).days)
        except ValueError: age = 0
        idx = 0 if age <= 30 else 1 if age <= 60 else 2 if age <= 90 else 3
        buckets[idx] = (buckets[idx][0], buckets[idx][1] + float(r["amount"] or 0) - float(r["paid"] or 0))
    months = db().execute("SELECT substr(created,1,7) m, SUM(amount) s FROM payments "
                          "WHERE date(created) BETWEEN date(?) AND date(?) GROUP BY m ORDER BY m DESC",
                          (dfrom, dto)).fetchall()
    sources = db().execute("SELECT COALESCE(NULLIF(source,''),'Не указан') nm, COUNT(*) n FROM orders "
                           "WHERE archived=0 AND date(COALESCE(NULLIF(created_iso,''), updated_at)) BETWEEN date(?) AND date(?) "
                           "GROUP BY nm ORDER BY n DESC", (dfrom, dto)).fetchall()
    top = db().execute("SELECT COALESCE(c.name, NULLIF(o.client,''), 'Без клиента') nm, SUM(p.amount) s "
                       "FROM payments p JOIN orders o ON o.id=p.order_id LEFT JOIN clients c ON c.id=o.client_id "
                       "WHERE date(p.created) BETWEEN date(?) AND date(?) GROUP BY nm ORDER BY s DESC LIMIT 10",
                       (dfrom, dto)).fetchall()
    repeat_clients = db().execute("SELECT COUNT(*) FROM (SELECT client_id FROM orders WHERE client_id IS NOT NULL "
                                  "AND archived=0 GROUP BY client_id HAVING COUNT(*)>=2)").fetchone()[0]
    clients_n = db().execute("SELECT COUNT(DISTINCT client_id) FROM orders WHERE client_id IS NOT NULL AND archived=0").fetchone()[0]
    cycle = db().execute("SELECT AVG(julianday(completed_at)-julianday(created_iso)) d FROM orders "
                         "WHERE completed_at IS NOT NULL AND date(completed_at) BETWEEN date(?) AND date(?)",
                         (dfrom, dto)).fetchone()[0]
    rate = hourly_rate()
    margin_rows = []
    if rate:
        agg = db().execute(
            "SELECT o.id, o.title, o.amount, COALESCE(t.sec,0) sec, COALESCE(c.s,0) extra "
            "FROM orders o LEFT JOIN (SELECT order_id, SUM(timer_seconds) sec FROM tasks GROUP BY order_id) t ON t.order_id=o.id "
            "LEFT JOIN (SELECT order_id, SUM(amount) s FROM order_costs GROUP BY order_id) c ON c.order_id=o.id "
            "WHERE o.archived=0 AND o.amount>0").fetchall()
        for r in agg:
            cost = float(r["sec"] or 0) / 3600 * rate + float(r["extra"] or 0)
            m = float(r["amount"] or 0) - cost
            if m < 0: margin_rows.append((r, cost, m))
        margin_rows.sort(key=lambda x: x[2])
    body = ("<form method='get' class='filters' style='margin-bottom:14px'>"
            f"<input type='date' name='from' value='{dfrom}' aria-label='С даты'>"
            f"<input type='date' name='to' value='{dto}' aria-label='По дату'>"
            "<button style='flex:none'>Показать</button>"
            "<a href='/reports' style='align-self:center'>весь год</a></form>"
            f"<p class='mute'>Период: {dfrom} — {dto}</p><div class='kpi'>"
            f"<div><span>Оплачено за период</span><b>{money(total_paid)}</b></div>"
            f"<div><span>Новых заказов</span><b>{period_n}</b></div>"
            f"<div><span>Сумма новых заказов</span><b>{money(period_sum)}</b></div>"
            f"<div><span>Средний чек</span><b>{money(avg_check)}</b></div>"
            f"<div><span>Долг сейчас</span><b style='color:{'var(--warn)' if debt > 0 else 'inherit'}'>{money(debt)}</b></div>"
            + (f"<div><span>Средний срок, дней</span><b>{float(cycle):.0f}</b></div>" if cycle else "")
            + "</div>"
            f"<h2>Дебиторка по срокам</h2><table><tr><th>Возраст долга</th><th>Сумма</th></tr>"
            + "".join(f"<tr><td>{k}</td><td>{money(v)}</td></tr>" for k, v in buckets)
            + "</table>"
            f"<h2>Поступления по месяцам</h2><table><tr><th>Месяц</th><th>Сумма</th></tr>")
    body += "".join(f"<tr><td>{m['m']}</td><td>{money(m['s'])}</td></tr>" for m in months) or "<tr><td colspan='2' class='mute'>Поступлений нет</td></tr>"
    body += "</table><h2>Источники заказов за период</h2><table><tr><th>Источник</th><th>Заказов</th></tr>"
    body += "".join(f"<tr><td>{_html.escape(s['nm'])}</td><td>{s['n']}</td></tr>" for s in sources)
    body += ("</table><h2>Клиенты</h2><p>Повторных клиентов: <b>" + str(repeat_clients) + "</b> из " + str(clients_n) +
             f" · средний LTV: <b>{money(total_paid / clients_n if clients_n else 0)}</b></p>")
    body += "<h2>Топ клиентов по оплатам за период</h2><table><tr><th>Клиент</th><th>Оплачено</th></tr>"
    body += "".join(f"<tr><td>{_html.escape(t['nm'])}</td><td>{money(t['s'])}</td></tr>" for t in top)
    body += "</table>"
    if margin_rows:
        body += "<h2>Убыточные заказы</h2><table><tr><th>№</th><th>Заказ</th><th>Сумма</th><th>Себестоимость</th><th>Маржа</th></tr>"
        for r, cost, m in margin_rows[:15]:
            body += (f"<tr><td><a href='{url_for('order', oid=r['id'])}'>{r['id']}</a></td><td>{_html.escape(r['title'])}</td>"
                     f"<td>{money(r['amount'])}</td><td>{money(cost)}</td><td style='color:var(--warn)'>{money(m)}</td></tr>")
        body += "</table>"
    body += ("<h2>Выгрузка</h2><p><a href='/export/xlsx/orders'>Заказы (XLSX)</a> · "
             "<a href='/export/xlsx/payments'>Платежи (XLSX)</a> · <a href='/export/xlsx/documents'>Реестр документов (XLSX)</a> · "
             "<a href='/export/orders.csv'>Заказы (CSV)</a> · <a href='/export/payments.csv'>Платежи (CSV)</a></p>"
             "<h2>Последние платежи</h2><table><tr><th>Когда</th><th>Заказ</th><th>Сумма</th><th>Примечание</th></tr>")
    for p in db().execute("SELECT p.*, o.title otitle FROM payments p JOIN orders o ON o.id=p.order_id ORDER BY p.id DESC LIMIT 15").fetchall():
        body += (f"<tr><td>{_html.escape(p['created'] or '')}</td><td>№{p['order_id']} {_html.escape(p['otitle'] or '')}</td>"
                 f"<td>{money(p['amount'])}</td><td>{_html.escape(p['note'] or '')}</td></tr>")
    body += "</table>"
    return render("reports", rep_html=body)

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
    elif action == "deadline":
        dval = (request.form.get("new_deadline") or "").strip()
        if dval:
            try: dval = date.fromisoformat(dval).isoformat()
            except ValueError: flash("Неверная дата срока"); return back_to(url_for("index"))
        field, value, done = "deadline", dval, "Срок изменён"
    else:
        flash("Неизвестное действие"); return back_to(url_for("index"))
    done_n = 0
    for oid in ids:
        old = db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not old: continue
        if old["archived"] and field != "status":
            continue
        db().execute(f"UPDATE orders SET {field}=?, updated_at=? WHERE id=?", (value, iso_now(), oid))
        if field == "status":
            db().execute("UPDATE orders SET completed_at=CASE WHEN ?='Выполнен' THEN ? ELSE NULL END WHERE id=?",
                         (value, iso_now(), oid))
            audit("status", "order", oid, old["status"], value, note="массово")
            auto_notify_order(get_order(oid), old["status"], value)
        elif field == "assignee_id":
            audit("edit", "order", oid, old["assignee_id"], value, note="исполнитель (массово)")
        elif field == "deadline":
            audit("edit", "order", oid, old["deadline"] or "—", value or "—", note="срок (массово)")
        done_n += 1
    db().commit(); flash(f"{done}: {done_n}")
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
    search_reindex()
    items = search_rows(q, 12)
    if is_mgr():
        like = f"%{q}%"
        for u in db().execute("SELECT id,full_name FROM users WHERE full_name LIKE ? LIMIT 3", (like,)).fetchall():
            items.append({"label": u["full_name"], "hint": "сотрудник", "url": url_for("users")})
    return {"items": items[:14]}

# --- бэкап: проверка и облачная копия ---
def verify_backup(p):
    try:
        with zipfile.ZipFile(p) as zf:
            names = zf.namelist()
            if "orders.db" not in names: return False, "в архиве нет orders.db"
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                zf.extract("orders.db", td)
                con = sqlite3.connect(Path(td) / "orders.db")
                try:
                    if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok": return False, "база внутри повреждена"
                finally:
                    con.close()                      # на Windows без close() временную папку не удалить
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

# ---------- страницы ошибок на русском ----------
def _public_error(code, title, text):
    """Простая страница ошибки. Работает и для клиентских ссылок, где входа нет."""
    return simple_page(title, f"<p>{text}</p><p><a href='{url_for('index')}'>Перейти к заказам</a></p>"), code

@app.errorhandler(403)
def error_403(_e):
    return _public_error(403, "Доступ закрыт", "У вас нет прав на это действие.")

@app.errorhandler(404)
def error_404(_e):
    return _public_error(404, "Страница не найдена", "Страница удалена или адрес введён с ошибкой.")

@app.errorhandler(405)
def error_405(_e):
    return _public_error(405, "Действие не разрешено", "Так это действие открыть нельзя. Вернитесь назад и повторите с кнопки.")

@app.errorhandler(413)
def error_413(_e):
    return _public_error(413, "Файл слишком большой", "Файл больше допустимого размера. Загрузите файл меньшего размера.")

@app.errorhandler(500)
def error_500(e):
    try: app.logger.error("Ошибка 500", exc_info=getattr(e, "original_exception", None))
    except Exception: pass
    try: db().rollback()
    except Exception: pass
    return _public_error(500, "Ошибка программы", "Программа не смогла выполнить действие. Попробуйте ещё раз. Если ошибка повторится, покажите файл app.log из папки программы.")

# ---------- документы, заявки, деньги, безопасность (3.10) ----------
DOC_STATUSES = ["Черновик", "Отправлено", "Согласовано", "Отказ"]

def company_info():
    """Реквизиты исполнителя для КП и счёта (Настройки → документы)."""
    st = load_settings()
    def v(k, d=""):
        return str(st.get(k) or cfg(k, d) or "").strip()
    return {"name": v("COMPANY_NAME"), "inn": v("COMPANY_INN"), "addr": v("COMPANY_ADDRESS"),
            "phone": v("COMPANY_PHONE"), "email": v("COMPANY_EMAIL"), "bank": v("COMPANY_BANK"),
            "sign": v("COMPANY_SIGN"),
            "terms": v("QUOTE_TERMS", "Оплата: 50% предоплата, остальное после утверждения макета. Сроки — после согласования.")}

def quote_number(o):
    """Постоянный номер документа: КП-2026-001."""
    if o["quote_no"]: return o["quote_no"]
    k = "quote_seq:" + str(date.today().year)
    n = int(kv_get(k, "0") or 0) + 1
    kv_set(k, str(n))
    no = f"{o['quote_kind'] or 'КП'}-{date.today().year}-{n:03d}"
    db().execute("UPDATE orders SET quote_no=? WHERE id=?", (no, o["id"])); db().commit()
    return no

def quote_totals(o):
    items = db().execute("SELECT * FROM quote_items WHERE order_id=? ORDER BY id", (o["id"],)).fetchall()
    base = round(sum(float(i["qty"] or 0) * float(i["price"] or 0) for i in items), 2)
    try: disc = float(o["quote_discount"] or 0)
    except (TypeError, ValueError): disc = 0
    disc = max(0.0, min(disc, 100.0))
    return items, base, round(base * (1 - disc / 100), 2), disc

def _pdf_font():
    for p in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            if Path(p).exists(): return p
        except OSError: pass
    return None

def quote_pdf_bytes(o):
    """PDF документа с кириллицей (PyMuPDF + системный шрифт)."""
    import fitz
    info = company_info()
    items, base, total, disc = quote_totals(o)
    cl = get_client(o["client_id"]) if o["client_id"] else None
    kind = o["quote_kind"] or "КП"
    number = o["quote_no"] or quote_number(o)
    font = _pdf_font()
    doc = fitz.open()
    state = {"page": doc.new_page(width=595, height=842), "y": 56, "font": "F0" if font else "helv"}
    def newpage():
        state["page"] = doc.new_page(width=595, height=842)
        if font:
            try: state["page"].insert_font(fontname="F0", fontfile=font)
            except Exception: state["font"] = "helv"
        state["y"] = 56
    if font:
        try: state["page"].insert_font(fontname="F0", fontfile=font)
        except Exception: state["font"] = "helv"
    def line(s, size=10, x=50, gray=0.15, gap=1.6):
        if state["y"] > 790: newpage()
        try:
            state["page"].insert_text((x, state["y"]), s, fontname=state["font"], fontsize=size,
                                      color=(gray, gray, gray))
        except Exception:
            state["page"].insert_text((x, state["y"]), s[:120], fontname="helv", fontsize=size)
        state["y"] += size * gap
    line(info["name"] or "Исполнитель", 15)
    for s in (info["addr"], info["phone"] and "Тел.: " + info["phone"], info["email"],
              info["inn"] and "ИНН: " + info["inn"], info["bank"]):
        if s: line(s, 9, gray=0.35, gap=1.45)
    state["y"] += 8
    state["page"].draw_line((50, state["y"]), (545, state["y"]), color=(0.8, 0.8, 0.8))
    state["y"] += 22
    line(f"{kind} № {number} от {date.today().strftime('%d.%m.%Y')}", 13)
    state["y"] += 4
    line("Клиент: " + (cl["name"] if cl else (o["client"] or "—")), 10)
    if cl and cl["phone"]: line("Телефон: " + cl["phone"], 9, gray=0.35)
    line(f"Заказ №{o['id']}: {o['title']}", 9, gray=0.35)
    if o["deadline"]: line("Срок: " + fmt_date(o["deadline"]), 9, gray=0.35)
    state["y"] += 10
    def row(cells, size=9, gray=0.15, gap=1.9):
        if state["y"] > 790: newpage()
        for x, s in cells: 
            try: state["page"].insert_text((x, state["y"]), str(s)[:60], fontname=state["font"], fontsize=size, color=(gray, gray, gray))
            except Exception: state["page"].insert_text((x, state["y"]), str(s)[:40].encode("ascii", "replace").decode(), fontname="helv", fontsize=size)
        state["y"] += size * gap
    row([(50, "Позиция"), (360, "Кол-во"), (425, "Цена"), (500, "Сумма")], 8, 0.45)
    state["page"].draw_line((50, state["y"] - 6), (545, state["y"] - 6), color=(0.85, 0.85, 0.85))
    for i in items:
        s = float(i["qty"] or 0) * float(i["price"] or 0)
        row([(50, i["name"]), (360, f"{float(i['qty'] or 0):g}"), (425, money(i["price"])), (500, money(s))], 9)
    state["y"] += 6
    state["page"].draw_line((50, state["y"]), (545, state["y"]), color=(0.85, 0.85, 0.85))
    state["y"] += 18
    if disc: line(f"Скидка: {disc:g}%", 10, x=390)
    line("Итого: " + money(total), 13, x=390)
    if info["terms"]:
        state["y"] += 14
        line("Условия:", 9, gray=0.45)
        for chunk in [info["terms"][i:i + 95] for i in range(0, len(info["terms"]), 95)][:6]: line(chunk, 9, gray=0.35)
    if info["sign"]:
        state["y"] += 20
        line(info["sign"], 10, gray=0.35)
    try: doc.subset_fonts()
    except Exception: pass
    data = doc.tobytes(); doc.close()
    return data

def quote_doc_body(o):
    """Печатная версия документа (HTML + печать/PDF через диалог браузера)."""
    info = company_info()
    items, base, total, disc = quote_totals(o)
    cl = get_client(o["client_id"]) if o["client_id"] else None
    kind = _html.escape(o["quote_kind"] or "КП")
    number = _html.escape(quote_number(o))
    e = _html.escape
    head = (f"<div class='doc-head'><div><div class='co'>{e(info['name'] or 'Исполнитель')}</div>"
            f"<div class='sm'>{' · '.join([x for x in (info['addr'], info['phone'], info['email'], ('ИНН ' + info['inn']) if info['inn'] else '') if x])}</div></div>"
            f"<div class='sm right'>{e(date.today().strftime('%d.%m.%Y'))}</div></div>"
            f"<h1>{kind} № {number}</h1>"
            f"<p><b>Клиент:</b> {e(cl['name'] if cl else (o['client'] or '—'))}"
            + (f" · {e(cl['phone'])}" if cl and cl['phone'] else "") + f"<br><span class='sm'>Заказ №{o['id']}: {e(o['title'])}" + (f" · срок {e(fmt_date(o['deadline']))}" if o['deadline'] else '') + "</span></p>")
    rows = "".join(f"<tr><td>{e(i['name'])}</td><td class='r'>{float(i['qty'] or 0):g}</td>"
                   f"<td class='r'>{money(i['price'])}</td><td class='r'>{money(float(i['qty'] or 0) * float(i['price'] or 0))}</td></tr>" for i in items)
    tail = f"<table class='doc-t'><tr><th>Позиция</th><th class='r'>Кол-во</th><th class='r'>Цена</th><th class='r'>Сумма</th></tr>{rows}"\
           + "</table>" + (f"<p class='r sm'>Скидка: {disc:g}%</p>" if disc else "") + f"<p class='r total'>Итого: {money(total)}</p>"
    if info["terms"]: tail += f"<div class='terms'><b>Условия</b><br>{e(info['terms']).replace(chr(10), '<br>')}</div>"
    if info["sign"]: tail += f"<p class='sign'>{e(info['sign'])}</p>"
    return head + tail

@app.route("/order/<int:oid>/doc")
@manager_only
def quote_doc(oid):
    o = get_order(oid)
    css = ("body{background:#fff;color:#111;max-width:760px;margin:24px auto;font:14px/1.5 Arial,sans-serif}"
           ".doc-head{display:flex;justify-content:space-between;gap:12px;border-bottom:2px solid #111;padding-bottom:10px}"
           ".co{font-size:19px;font-weight:700}.sm,.right{color:#555;font-size:12px}.right{text-align:right}"
           "h1{font-size:18px;margin:18px 0 8px}.doc-t{width:100%;border-collapse:collapse;margin-top:12px}"
           ".doc-t th{background:#f1f1f1;text-align:left;text-transform:none;color:#111}.doc-t th,.doc-t td{border-bottom:1px solid #ddd;padding:7px 6px}"
           ".r{text-align:right}.total{font-size:17px;font-weight:700}.terms{margin-top:18px;color:#333}.sign{margin-top:26px;color:#333}"
           "a.top{color:#0f766e}.actions{margin:14px 0;display:flex;gap:8px}button{padding:8px 14px;border:1px solid #ccc;background:#f7f7f7;border-radius:6px;cursor:pointer}"
           "@media print{a.top,.actions{display:none}body{margin:0 auto}}")
    body = (f"<div class='actions'><button onclick='window.print()'>🖨 Печать / PDF</button>"
            f"<a class='top' href='{url_for('quote_pdf', oid=oid)}'>⬇ Скачать PDF</a>"
            f"<a class='top' href='{url_for('quote_page', oid=oid)}'>← К КП</a></div>" + quote_doc_body(o))
    return simple_page(f"{o['quote_kind'] or 'КП'} по заказу №{oid}", body, css)

@app.route("/order/<int:oid>/quote.pdf")
@manager_only
def quote_pdf(oid):
    o = get_order(oid)
    try:
        data = quote_pdf_bytes(o)
    except Exception as ex:
        flash(f"Не удалось собрать PDF: {ex}"); return redirect(url_for("quote_page", oid=oid))
    name = f"{(o['quote_kind'] or 'КП').replace(' ', '_')}_{o['quote_no'] or o['id']}.pdf"
    return send_file(io.BytesIO(data), mimetype="application/pdf", as_attachment=True, download_name=name)

@app.route("/order/<int:oid>/quote/settings", methods=["POST"])
@manager_only
def quote_settings(oid):
    o = get_order(oid)
    kind = request.form.get("kind") if request.form.get("kind") in ("КП", "Счёт") else "КП"
    try: disc = float((request.form.get("discount") or "0").replace(",", "."))
    except ValueError: disc = 0
    disc = max(0.0, min(disc, 100.0))
    status = request.form.get("status") if request.form.get("status") in DOC_STATUSES else o["quote_status"] or "Черновик"
    sent = o["quote_sent"]
    if status == "Отправлено" and not sent: sent = iso_now()
    db().execute("UPDATE orders SET quote_kind=?, quote_discount=?, quote_status=?, quote_sent=? WHERE id=?",
                 (kind, disc, status, sent, oid)); db().commit()
    if request.form.get("make_number"): quote_number(get_order(oid))
    audit("quote", "order", oid, note=f"{kind}, скидка {disc:g}%, {status}")
    flash("Документ сохранён"); return redirect(url_for("quote_page", oid=oid))

# --- почта и сообщения клиенту ---
def smtp_send(to, subject, text, html_body=None):
    host, user = cfg("SMTP_HOST", ""), cfg("SMTP_USER", "")
    if not host: return False, "Почта не настроена: Настройки → уведомления"
    if not to: return False, "У клиента не указан e-mail"
    try:
        import smtplib
        from email.message import EmailMessage
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = cfg("SMTP_FROM", "") or user
        msg["To"] = to
        msg.set_content(text)
        if html_body: msg.add_alternative(html_body, subtype="html")
        port = int(cfg("SMTP_PORT", "465") or 465)
        srv = smtplib.SMTP_SSL(host, port, timeout=25) if port == 465 else smtplib.SMTP(host, port, timeout=25)
        if port != 465: srv.starttls()
        if user: srv.login(user, cfg("SMTP_PASS", ""))
        srv.send_message(msg); srv.quit()
        return True, ""
    except Exception as ex:
        return False, str(ex)[:300]

CHANNEL_LABELS = {"email": "Почта", "tg": "Telegram", "wa": "WhatsApp"}
EVENT_LABELS = {"custom": "Своё сообщение", "approve": "Материалы готовы", "ready": "Заказ готов",
                "remind": "Напоминание о сроке", "debt": "Напоминание об оплате"}
app.jinja_env.globals["CHANNEL_LABELS"] = CHANNEL_LABELS
app.jinja_env.globals["EVENT_LABELS"] = EVENT_LABELS

def mark_client_replied(oid):
    """Клиент ответил: снимаем флажок «ждём ответа» со всех отправок заказа."""
    try:
        db().execute("UPDATE client_outbox SET replied=1, replied_at=? WHERE order_id=? AND COALESCE(replied,0)=0",
                     (iso_now(), oid)); db().commit()
    except sqlite3.Error:
        pass

def _mail_text(msg, limit=4000):
    """Текст письма без HTML и без цитат предыдущих писем."""
    parts = []
    walk = msg.walk() if msg.is_multipart() else [msg]
    for part in walk:
        if part.get_content_type() != "text/plain": continue
        if "attachment" in (part.get("Content-Disposition") or ""): continue
        raw = part.get_payload(decode=True) or b""
        try: parts.append(raw.decode(part.get_content_charset() or "utf-8", "replace"))
        except (LookupError, UnicodeError): parts.append(raw.decode("utf-8", "replace"))
    lines = [ln for ln in "\n".join(parts).splitlines() if not ln.strip().startswith(">")]
    return "\n".join(lines).strip()[:limit]

def imap_configured():
    return bool(cfg("IMAP_HOST", "") and cfg("IMAP_USER", "") and cfg("IMAP_PASS", ""))

def fetch_imap_replies(limit=20):
    """Читает непрочитанные письма и добавляет ответы клиентов в историю заказов."""
    import imaplib, email as _email
    from email.header import decode_header, make_header
    from email.utils import parseaddr
    host = cfg("IMAP_HOST", "")
    try: port = int(cfg("IMAP_PORT", "993") or 993)
    except (TypeError, ValueError): port = 993
    user, password = cfg("IMAP_USER", ""), cfg("IMAP_PASS", "")
    folder = cfg("IMAP_FOLDER", "INBOX") or "INBOX"
    if not (host and user and password): return 0, "IMAP не настроен"
    srv = (imaplib.IMAP4_SSL(host, port, timeout=30) if str(cfg("IMAP_SSL", "1")) != "0"
           else imaplib.IMAP4(host, port, timeout=30))
    n = 0
    try:
        srv.login(user, password)
        srv.select(folder)
        typ, data = srv.search(None, "UNSEEN")
        ids = (data[0].split() if data and data[0] else [])[-max(1, int(limit)):]
        for iid in ids:
            typ, msgdata = srv.fetch(iid, "(RFC822)")
            raw = next((x[1] for x in msgdata if isinstance(x, tuple)), None)
            if not raw: continue
            msg = _email.message_from_bytes(raw)
            frm = (parseaddr(msg.get("From", ""))[1] or "").strip().lower()
            try: subj = str(make_header(decode_header(msg.get("Subject") or ""))).strip()
            except (LookupError, UnicodeError): subj = msg.get("Subject") or ""
            if not frm:
                srv.store(iid, "+FLAGS", "\\Seen"); continue
            cl = db().execute("SELECT * FROM clients WHERE lower(COALESCE(email,''))=?", (frm,)).fetchone()
            if not cl:
                srv.store(iid, "+FLAGS", "\\Seen"); continue
            o = db().execute("SELECT * FROM orders WHERE client_id=? ORDER BY (status<>'Выполнен'), id DESC LIMIT 1",
                             (cl["id"],)).fetchone()
            if not o:
                srv.store(iid, "+FLAGS", "\\Seen"); continue
            text = _mail_text(msg) or subj or "(письмо без текста)"
            body = f"Письмо с почты" + (f" · {subj}" if subj else "") + f"\n{text}"
            db().execute("INSERT INTO messages(order_id,author_type,author_name,text,created) VALUES(?,?,?,?,?)",
                         (o["id"], "client", f"{cl['name']} (почта)", body[:4000],
                          datetime.now().strftime("%d.%m.%Y %H:%M")))
            db().commit(); touch(o["id"]); mark_client_replied(o["id"])
            push(f"✉ Ответ клиента «{cl['name']}» по заказу №{o['id']}: {text[:200]}")
            srv.store(iid, "+FLAGS", "\\Seen")
            n += 1
        return n, ""
    finally:
        try: srv.logout()
        except Exception: pass

def imap_loop():
    """Фоновая проверка почты, если IMAP настроен."""
    time.sleep(90)
    while True:
        try:
            if imap_configured():
                with app.app_context():
                    n, err = fetch_imap_replies()
                    if err: log.warning("IMAP: %s", err)
                    elif n: log.info("IMAP: добавлено ответов клиентов: %s", n)
        except Exception as e:
            log.warning("IMAP: %s", e)
        try: minutes = max(1, int(cfg("IMAP_INTERVAL", "10") or 10))
        except (TypeError, ValueError): minutes = 10
        time.sleep(minutes * 60)

def telegram_send(chat_id, text, token=None):
    """Отправка клиенту в Telegram через бота. Нужен числовой chat_id клиента."""
    token = (token or load_settings().get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (chat_id or "").strip()
    if not token: return False, "не задан токен бота (Настройки → Уведомления)"
    if not re.fullmatch(r"-?\d{5,20}", chat_id): return False, "у клиента не указан числовой chat_id"
    try:
        from urllib.request import Request, urlopen
        from urllib.parse import urlencode
        data = urlencode({"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": "1"}).encode()
        req = Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data, method="POST")
        with urlopen(req, timeout=20) as r: j = json.loads(r.read().decode("utf-8"))
        if j.get("ok"): return True, None
        return False, j.get("description") or "Telegram вернул ошибку"
    except Exception as e:
        return False, str(e)[:300]

def client_notify(o, event, text, channel="email", subject="", to=""):
    cl = get_client(o["client_id"]) if o["client_id"] else None
    to = (to or (cl["email"] if cl else "") or "").strip()
    subject = subject or f"Заказ №{o['id']}: {o['title']}"
    ok, err = (False, "неизвестный канал")
    if channel == "email": ok, err = smtp_send(to, subject, text)
    db().execute("INSERT INTO client_outbox(order_id,client_id,channel,event,status,error,created,who,subject,body) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (o["id"], o["client_id"], channel, event, "ok" if ok else "error", err or None,
                  iso_now(), actor(), subject, text))
    db().commit()
    return ok, err, to

MSG_TEMPLATE_LABELS = {"approve": "Материалы готовы к согласованию", "ready": "Заказ готов",
                     "remind": "Напоминание о сроке", "debt": "Напоминание об оплате",
                     "custom": "Своё сообщение"}
MSG_TEMPLATE_DEFAULTS = {
    "approve": "Здравствуйте! По заказу №{id} «{title}» готовы материалы для согласования.\n"
               "Посмотреть и оставить замечания: {link}",
    "ready": "Здравствуйте! Заказ №{id} «{title}» готов. Все файлы доступны по ссылке: {link}",
    "remind": "Здравствуйте! Напоминаем о заказе №{id} «{title}»{deadline}. Ссылка: {link}",
    "debt": "Здравствуйте! Напоминаем об оплате по заказу №{id} «{title}». Сумма к оплате: {debt}",
    "custom": "Здравствуйте, {hi}!",
}

def saved_msg_templates():
    try:
        d = json.loads(kv_get("msg_templates", "") or "{}")
    except (TypeError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}

def _fill_tpl(t, vals):
    for k, v in vals.items(): t = str(t).replace("{" + k + "}", str(v))
    return t

def message_templates(o):
    """Готовые тексты для клиента. Меняются в Настройки → Шаблоны сообщений."""
    link = url_for("client_view", token=ensure_share_token(o["id"]), _external=True)
    cl = get_client(o["client_id"]) if o["client_id"] else None
    hi = (cl["name"] if cl else (o["client"] or "")) or "Здравствуйте"
    vals = {"id": o["id"], "title": o["title"], "link": link, "hi": hi,
            "deadline": (f", срок {o['deadline']}" if o["deadline"] else ""),
            "debt": money(max(0, float(o["amount"] or 0) - order_paid(o["id"])))}
    saved = saved_msg_templates()
    return {k: _fill_tpl(saved.get(k) or d, vals) for k, d in MSG_TEMPLATE_DEFAULTS.items()}

@app.route("/settings/messages", methods=["GET", "POST"])
@manager_only
def settings_messages():
    if request.method == "POST":
        if request.form.get("reset"):
            kv_set("msg_templates", "")
            flash("Шаблоны возвращены к стандартным")
        else:
            d = {k: (request.form.get(k) or "").strip()[:5000] for k in MSG_TEMPLATE_DEFAULTS}
            kv_set("msg_templates", json.dumps(d, ensure_ascii=False))
            flash("Шаблоны сохранены")
        return redirect(url_for("settings_messages"))
    return render("settings_messages", defaults=MSG_TEMPLATE_DEFAULTS, saved=saved_msg_templates(),
                  labels=MSG_TEMPLATE_LABELS)

@app.route("/order/<int:oid>/notify", methods=["POST"])
@manager_only
def order_notify(oid):
    o = get_order(oid)
    channel = request.form.get("channel", "email")
    if channel not in ("email", "tg", "wa"):
        flash("Неизвестный канал отправки")
        return redirect(url_for("order", oid=oid) + "#msg")
    event = request.form.get("event", "custom")
    text = (request.form.get("text") or "").strip()[:8000] or message_templates(o).get(event, "")
    subject = ((request.form.get("subject") or f"Заказ №{o['id']}: {o['title']}").strip())[:300]
    if not text: flash("Пустое сообщение"); return redirect(url_for("order", oid=oid) + "#msg")
    if channel == "email":
        ok, err, to = client_notify(o, event, text, "email", subject)
        flash(f"Письмо отправлено на {to}" if ok else f"Не отправлено: {err}")
        return redirect(url_for("order", oid=oid) + "#msg")
    cl = get_client(o["client_id"]) if o["client_id"] else None
    val = (cl["telegram"] if channel == "tg" else cl["whatsapp"]) if cl else ""
    if channel == "tg" and re.fullmatch(r"-?\d{5,20}", (val or "").strip()):
        ok2, err2 = telegram_send(val, text)
        if ok2:
            db().execute("INSERT INTO client_outbox(order_id,client_id,channel,event,status,error,created,who,subject,body) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (o["id"], o["client_id"], channel, event, "ok", None, iso_now(), actor(), subject, text)); db().commit()
            flash("Сообщение отправлено в Telegram")
            return redirect(url_for("order", oid=oid) + "#msg")
        flash(f"Telegram не отправил: {err2}. Открываю чат вручную.")
    url = chat_url("tg" if channel == "tg" else "wa", val or "") if val else None
    title = "Telegram" if channel == "tg" else "WhatsApp"
    err = None if url else f"У клиента не указан {title}"
    db().execute("INSERT INTO client_outbox(order_id,client_id,channel,event,status,error,created,who,subject,body) VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (o["id"], o["client_id"], channel, event, "manual" if url else "error", err,
                  iso_now(), actor(), subject, text)); db().commit()
    if not url:
        flash(f"Не отправлено: {err}. Заполните контакт в карточке клиента")
        return redirect(url_for("order", oid=oid) + "#msg")
    return redirect(url)                         # сразу открываем чат с клиентом

@app.route("/order/<int:oid>/replied", methods=["POST"])
@manager_only
def order_replied(oid):
    o = get_order(oid)
    mark_client_replied(oid)
    audit("replied", "order", oid, note="клиент ответил")
    flash("Отмечено: клиент ответил")
    return redirect(url_for("order", oid=oid) + "#msg")

@app.route("/order/<int:oid>/outbox/<int:mid>/resend", methods=["POST"])
@manager_only
def outbox_resend(oid, mid):
    """Повторная отправка из журнала: почта - сразу, Telegram/WhatsApp - открыть чат."""
    o = get_order(oid)
    m = db().execute("SELECT * FROM client_outbox WHERE id=? AND order_id=?", (mid, oid)).fetchone() or abort(404)
    channel = m["channel"] or "email"
    body = (m["body"] or "").strip()
    if not body:
        flash("В этой записи нет текста — повторить нельзя")
        return redirect(url_for("order", oid=oid) + "#msg")
    if channel == "email":
        ok, err, to = client_notify(o, m["event"] or "custom", body, "email", m["subject"] or "")
        flash(f"Письмо отправлено на {to}" if ok else f"Не отправлено: {err}")
        return redirect(url_for("order", oid=oid) + "#msg")
    cl = get_client(o["client_id"]) if o["client_id"] else None
    val = (cl["telegram"] if channel == "tg" else cl["whatsapp"]) if cl else ""
    if channel == "tg" and re.fullmatch(r"-?\d{5,20}", (val or "").strip()):
        ok2, err2 = telegram_send(val, body)
        if ok2:
            db().execute("INSERT INTO client_outbox(order_id,client_id,channel,event,status,error,created,who,subject,body) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (o["id"], o["client_id"], channel, m["event"], "ok", None, iso_now(), actor(), m["subject"], body)); db().commit()
            flash("Сообщение отправлено в Telegram")
            return redirect(url_for("order", oid=oid) + "#msg")
        flash(f"Telegram не отправил: {err2}. Открываю чат вручную.")
    url = chat_url("tg" if channel == "tg" else "wa", val or "") if val else None
    title = "Telegram" if channel == "tg" else "WhatsApp"
    err = None if url else f"У клиента не указан {title}"
    db().execute("INSERT INTO client_outbox(order_id,client_id,channel,event,status,error,created,who,subject,body) VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (o["id"], o["client_id"], channel, m["event"], "manual" if url else "error", err,
                  iso_now(), actor(), m["subject"], body)); db().commit()
    if not url:
        flash(f"Не отправлено: {err}")
        return redirect(url_for("order", oid=oid) + "#msg")
    return redirect(url)

# --- затраты и маржа ---
def costs_for(oid):
    return db().execute("SELECT * FROM order_costs WHERE order_id=? ORDER BY id DESC", (oid,)).fetchall()

def costs_sum(oid):
    return round(float(db().execute("SELECT COALESCE(SUM(amount),0) FROM order_costs WHERE order_id=?", (oid,)).fetchone()[0] or 0), 2)

def order_margin(o):
    sec = order_seconds(o["id"]); rate = hourly_rate()
    time_cost = round(sec / 3600 * rate, 2)
    extra = costs_sum(o["id"])
    amount = round(float(o["amount"] or 0), 2)
    cost = round(time_cost + extra, 2)
    return {"hours": sec / 3600, "rate": rate, "time_cost": time_cost, "extra": extra,
            "cost": cost, "amount": amount, "margin": round(amount - cost, 2)}

@app.route("/order/<int:oid>/cost/add", methods=["POST"])
@manager_only
def cost_add(oid):
    o = get_order(oid)
    title = (request.form.get("title") or "").strip()
    amount = parse_money(request.form.get("amount"), 0)
    if not title or not amount:
        flash("Укажите название и сумму затраты"); return redirect(url_for("order", oid=oid) + "#money")
    db().execute("INSERT INTO order_costs(order_id,title,amount,created,who) VALUES(?,?,?,?,?)",
                 (oid, title, amount, iso_now(), actor())); db().commit()
    audit("cost", "order", oid, note=f"{title}: {amount}")
    touch(oid); flash("Затрата добавлена")
    return redirect(url_for("order", oid=oid) + "#money")

@app.route("/cost/<int:cid>/delete", methods=["POST"])
@manager_only
def cost_delete(cid):
    r = db().execute("SELECT * FROM order_costs WHERE id=?", (cid,)).fetchone() or abort(404)
    db().execute("DELETE FROM order_costs WHERE id=?", (cid,)); db().commit()
    return redirect(url_for("order", oid=r["order_id"]) + "#money")

# --- повтор заказа и регулярные заказы ---
def repeat_order(oid, days=None):
    src = get_order(oid)
    dd = int(days or src["repeat_days"] or 7)
    if dd < 1: dd = 7
    due = (date.today() + timedelta(days=dd)).isoformat()
    sid = src["series_id"] or src["id"]
    cur = db().execute("INSERT INTO orders(title,client,client_id,description,deadline,status,folder,created,created_iso,"
                       "assignee_id,source,amount,repeat_days,series_id,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (src["title"], src["client"], src["client_id"], src["description"], due, "Новый", "",
                        iso_now(), iso_now(), src["assignee_id"], src["source"], src["amount"], dd, sid, iso_now()))
    nid = cur.lastrowid
    try: init_order_folder(nid, src["title"])
    except OSError: pass
    for it in db().execute("SELECT name,qty,price FROM quote_items WHERE order_id=?", (oid,)).fetchall():
        db().execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)", (nid, it["name"], it["qty"], it["price"]))
    for t in db().execute("SELECT title,description,assignee_id,due,priority FROM tasks WHERE order_id=?", (oid,)).fetchall():
        due_t = ""
        if t["due"]:
            try: due_t = (date.fromisoformat(t["due"]) + timedelta(days=dd)).isoformat()
            except ValueError: due_t = ""
        db().execute("INSERT INTO tasks(order_id,title,description,assignee_id,due,status,priority,created,updated,created_by) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (nid, t["title"], t["description"], t["assignee_id"], due_t, "Новая", t["priority"],
                      iso_now(), iso_now(), (g.user["id"] if getattr(g, "user", None) else None)))
    db().commit()
    audit("repeat", "order", nid, note=f"повтор заказа №{oid}")
    return nid

@app.route("/order/<int:oid>/repeat", methods=["POST"])
@manager_only
def order_repeat(oid):
    o = get_order(oid)
    try: days = int(request.form.get("days") or 0)
    except ValueError: days = 0
    nid = repeat_order(oid, days or None)
    flash(f"Создана копия заказа: №{nid}")
    return redirect(url_for("order", oid=nid))

def run_auto_repeats():
    """Регулярные заказы: копия создаётся после сдачи, не чаще раза в день."""
    today_s = date.today().isoformat()
    if kv_get("auto_repeat_day", "") == today_s: return
    for o in db().execute("SELECT * FROM orders WHERE archived=0 AND repeat_days>0 AND status='Выполнен'").fetchall():
        stamp = o["updated_at"] or ""
        try: last = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            try: last = datetime.strptime(o["created"] or "", "%d.%m.%Y %H:%M")
            except (TypeError, ValueError): continue
        if datetime.now() < last + timedelta(days=int(o["repeat_days"])): continue
        sid = o["series_id"] or o["id"]
        if db().execute("SELECT 1 FROM orders WHERE (series_id=? OR id=?) AND id>?", (sid, sid, o["id"])).fetchone(): continue
        try: repeat_order(o["id"])
        except Exception: pass
    kv_set("auto_repeat_day", today_s)

# --- сохранённые фильтры ---
def user_filters():
    if not g.user: return []
    return db().execute("SELECT * FROM saved_filters WHERE user_id=? ORDER BY id", (g.user["id"],)).fetchall()

@app.route("/filters/save", methods=["POST"])
def filter_save():
    if not g.user: return redirect(url_for("login"))
    name = (request.form.get("name") or "").strip()[:60]
    query = (request.form.get("query") or "").strip()[:900]
    if not name:
        flash("Введите название фильтра"); return redirect(url_for("index"))
    db().execute("INSERT INTO saved_filters(user_id,name,query,created) VALUES(?,?,?,?)",
                 (g.user["id"], name, query, iso_now())); db().commit()
    flash("Фильтр сохранён: " + name)
    return redirect(url_for("index") + (("?" + query) if query else ""))

@app.route("/filters/<int:fid>/delete", methods=["POST"])
def filter_delete(fid):
    if not g.user: return redirect(url_for("login"))
    db().execute("DELETE FROM saved_filters WHERE id=? AND user_id=?", (fid, g.user["id"])); db().commit()
    return redirect(url_for("index"))

# --- календарь-сводка «Горит» и доска ---
def burning_items(uid=None):
    """Просроченные и ближайшие заказы/задачи."""
    me = getattr(g, "user", None)
    where, args = ("1=1", []) if (me and can_view_all()) else ("o.assignee_id=?", [me["id"] if me else -1])
    orders = db().execute(f"SELECT o.* FROM orders o WHERE o.archived=0 AND o.status<>'Выполнен' AND {where} "
                          "AND o.deadline IS NOT NULL AND o.deadline<>'' ORDER BY o.deadline", args).fetchall()
    twhere, targs = ("1=1", []) if (g.user and can_view_all()) else ("(t.assignee_id=? OR t.created_by=?)", [g.user["id"], g.user["id"]] if g.user else [-1, -1])
    tasks = db().execute(f"SELECT t.*, o.title otitle, u.full_name aname FROM tasks t JOIN orders o ON o.id=t.order_id "
                         "LEFT JOIN users u ON u.id=t.assignee_id WHERE t.status NOT IN ('Выполнена','Отменена') "
                         f"AND t.due IS NOT NULL AND t.due<>'' AND {twhere} ORDER BY t.due", targs).fetchall()
    return orders, tasks

def awaiting_replies():
    """Заказы, где отправили клиенту, а ответа нет дольше N дней."""
    try: days = max(1, int(cfg("REPLY_REMIND_DAYS", "2") or 2))
    except (TypeError, ValueError): days = 2
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    where, args = ("1=1", []) if can_view_all() else ("o.assignee_id=?", [g.user["id"] if g.user else -1])
    return db().execute(
        "SELECT o.*, MAX(c.created) last_at, COUNT(c.id) n FROM orders o "
        "JOIN client_outbox c ON c.order_id=o.id "
        f"WHERE o.archived=0 AND o.status<>'Выполнен' AND COALESCE(c.replied,0)=0 "
        f"AND c.status IN ('ok','manual') AND {where} "
        "GROUP BY o.id HAVING MAX(c.created)<=? ORDER BY last_at", args + [cutoff]).fetchall()

@app.route("/today")
def today_page():
    orders, tasks = burning_items()
    try: rdays = max(1, int(cfg("REPLY_REMIND_DAYS", "2") or 2))
    except (TypeError, ValueError): rdays = 2
    return render("today", orders=orders, tasks=tasks, today=date.today().isoformat(),
                  soon=(date.today() + timedelta(days=7)).isoformat(), awaiting=awaiting_replies(), reply_days=rdays,
                  names={u["id"]: u["full_name"] for u in db().execute("SELECT id, full_name FROM users")})

@app.route("/board")
def board_page():
    where, args = ("1=1", []) if can_view_all() else ("assignee_id=?", [g.user["id"]])
    rows = db().execute(f"SELECT * FROM orders WHERE archived=0 AND {where} ORDER BY deadline IS NULL, deadline, id DESC", args).fetchall()
    cols = {s: [o for o in rows if o["status"] == s] for s in STATUSES}
    return render("board", cols=cols, statuses=STATUSES, today_iso=date.today().isoformat(),
                  names={u["id"]: u["full_name"] for u in db().execute("SELECT id, full_name FROM users")},
                  cmap={r["id"]: r for r in db().execute("SELECT * FROM clients")})

@app.route("/api/order/<int:oid>/move", methods=["POST"])
def order_move(oid):
    """Перетаскивание на доске: JSON-ответ."""
    o = get_order(oid); s = (request.form.get("status") or "").strip()
    allowed = STATUSES if is_mgr() else EXECUTOR_STATUSES
    if s not in allowed: return {"ok": False, "msg": "нет прав"}, 403
    db().execute("UPDATE orders SET status=?,updated_at=?,completed_at=CASE WHEN ?='Выполнен' THEN ? ELSE NULL END WHERE id=?",
                 (s, iso_now(), s, iso_now(), oid)); db().commit()
    audit("status", "order", oid, o["status"], s)
    auto_notify_order(get_order(oid), o["status"], s)
    return {"ok": True, "status": s}

# --- вход: журнал, срок сессии, 2FA ---
def log_login(username, ok, note=""):
    try:
        db().execute("INSERT INTO login_log(at,username,ip,ok,note) VALUES(?,?,?,?,?)",
                     (iso_now(), (username or "")[:80], request.remote_addr, 1 if ok else 0, note[:200])); db().commit()
    except Exception: pass

def _totp_code(secret, step=None):
    import base64, hmac, struct
    pad = "=" * (-len(secret) % 8)
    key = base64.b32decode((secret + pad).upper(), casefold=True)
    counter = int((step if step is not None else time.time()) // 30)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    return f"{(struct.unpack('>I', mac[off:off + 4])[0] & 0x7fffffff) % 1000000:06d}"

def totp_verify(secret, code):
    if not secret: return False
    code = re.sub(r"\D", "", code or "")
    if len(code) != 6: return False
    now_t = time.time()
    return any(_totp_code(secret, now_t + w * 30) == code for w in (-1, 0, 1))

@app.route("/security", methods=["GET", "POST"])
@manager_only
def security_page():
    u = g.user
    if request.method == "POST":
        act = request.form.get("action")
        if act == "enable":
            secret = (request.form.get("secret") or "").strip().upper()
            if not totp_verify(secret, request.form.get("code")):
                flash("Код не подошёл. Проверьте время на телефоне и попробуйте снова.")
            else:
                db().execute("UPDATE users SET totp_secret=?, totp_enabled=1 WHERE id=?", (secret, u["id"])); db().commit()
                audit("2fa", "user", u["id"], note="включена"); flash("Двухфакторный вход включён")
        elif act == "disable":
            if not check_password_hash(u["password_hash"], request.form.get("password") or ""):
                flash("Неверный пароль")
            else:
                db().execute("UPDATE users SET totp_secret=NULL, totp_enabled=0 WHERE id=?", (u["id"],)); db().commit()
                audit("2fa", "user", u["id"], note="выключена"); flash("Двухфакторный вход выключен")
        elif act == "logout_all":
            db().execute("UPDATE users SET session_epoch=COALESCE(session_epoch,0)+1 WHERE id=?", (u["id"],)); db().commit()
            session.clear(); audit("logout_all", "user", u["id"], note="все сессии завершены")
            flash("Все сессии завершены. Войдите заново")
            return redirect(url_for("login"))
        return redirect(url_for("security_page"))
    secret = (u["totp_secret"] if u["totp_enabled"] else "").strip()
    if not secret:
        import base64
        secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    rows = db().execute("SELECT * FROM login_log ORDER BY id DESC LIMIT 100").fetchall()
    fails = db().execute("SELECT COUNT(*) FROM login_log WHERE ok=0 AND at>?", ((datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"),)).fetchone()[0]
    otpauth = f"otpauth://totp/{_html.escape(u['username'])}?secret={secret}&issuer=OrdersPanel"
    try: hours = max(1, int(cfg("SESSION_HOURS", "12") or 12))
    except ValueError: hours = 12
    return render("security", secret=secret, enabled=bool(u["totp_enabled"]), rows=rows, fails=fails,
                  otpauth=otpauth, hours=hours)

# --- состояние системы и диагностика файлов ---
def last_backup():
    """Последний снимок: имя, дата, размер, сколько всего снимков."""
    try:
        zips = sorted(BACKUP_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    if not zips: return None
    p = zips[0]; st = p.stat()
    return {"name": p.name, "at": datetime.fromtimestamp(st.st_mtime).strftime("%d.%m.%Y %H:%M"),
            "size": human(st.st_size), "count": len(zips)}

def system_state():
    up = int((datetime.now() - APP_STARTED).total_seconds() // 60)
    bak = last_backup()
    log_path = BASE / "app.log"
    try: log_size = human(log_path.stat().st_size) if log_path.exists() else "—"
    except OSError: log_size = "—"
    try: dbsize = human(DB_PATH.stat().st_size) if DB_PATH.exists() else "—"
    except OSError: dbsize = "—"
    return {"port": RUN_PORT or cfg("PORT", "5000"), "host": RUN_HOST or cfg("HOST", "127.0.0.1"),
            "uptime": (f"{up // 60} ч {up % 60} мин" if up >= 60 else f"{up} мин"),
            "backup": bak, "db": dbsize, "log_size": log_size,
            "update_source": cfg("UPDATE_SOURCE", "") or "не задан"}

def diagnostics_data():
    rows = db().execute("SELECT v.id, v.file_id, v.name, v.path, f.order_id, f.name AS fname "
                        "FROM file_versions v LEFT JOIN files f ON f.id=v.file_id").fetchall()
    missing = []
    known = set()
    for r in rows:
        p = Path(r["path"] or "")
        try: known.add(str(p.resolve()).lower())
        except OSError: pass
        if not r["path"] or not p.exists():
            missing.append(r)
    orphans, total, limit = [], 0, 20000
    skip = {"backups", "updates", "Корзина", "__pycache__"}
    try:
        for p in STORAGE_ROOT.rglob("*"):
            if total >= limit: break
            if p.is_dir():
                if p.name in skip and p.parent == STORAGE_ROOT: continue
                if any(part in skip for part in p.parts[len(STORAGE_ROOT.parts):]): continue
                continue
            total += 1
            try: key = str(p.resolve()).lower()
            except OSError: continue
            if key not in known: orphans.append(p)
    except OSError:
        pass
    journal, integrity, free = "?", "?", None
    try: journal = (db().execute("PRAGMA journal_mode").fetchone()[0] or "?").upper()
    except sqlite3.Error: pass
    try: integrity = "целая" if db().execute("PRAGMA quick_check(1)").fetchone()[0] == "ok" else "ошибка"
    except sqlite3.Error as e: integrity = f"ошибка: {e}"
    try: free = shutil.disk_usage(STORAGE_ROOT).free
    except OSError: pass
    return {"missing": missing, "lost": lost_files(), "orphans": orphans[:300], "scanned": total, "truncated": total >= limit,
            "version": APP_VERSION, "license": license_status()[0], "sys": system_state(),
            "dbsize": human(DB_PATH.stat().st_size) if DB_PATH.exists() else "?",
            "journal": journal, "integrity": integrity,
            "free": human(free) if free is not None else "?",
            "free_ok": free is None or free >= 1024 ** 3}

def lost_files():
    """Записи таблицы files, у которых нет файла на диске в папке заказа."""
    out = []
    try:
        rows = db().execute("SELECT f.*, o.title AS order_title, o.folder, o.archived, o.archive_root, o.archive_folder "
                            "FROM files f JOIN orders o ON o.id=f.order_id ORDER BY f.order_id, f.id").fetchall()
    except sqlite3.Error:
        return out
    for r in rows:
        kind = r["kind"] if r["kind"] in KINDS else "material"
        try:
            o = {"archived": r["archived"], "archive_root": r["archive_root"],
                 "archive_folder": r["archive_folder"], "folder": r["folder"]}
            p = order_base(o) / KINDS[kind] / r["name"]
        except Exception:
            continue
        if not p.is_file():
            out.append({"order_id": r["order_id"], "order_title": r["order_title"],
                        "file_id": r["id"], "name": r["name"], "kind": KINDS[kind],
                        "uploaded": r["uploaded"], "path": str(p)})
    return out

@app.route("/diagnostics")
@manager_only
def diagnostics_page():
    d = diagnostics_data()
    return render("diagnostics", d=d)

@app.route("/diagnostics/bundle")
@manager_only
def diagnostics_bundle():
    """Один архив для поддержки: версия, система, база, файлы, хвост журнала.
    Без паролей, ключей лицензии и самих файлов заказов."""
    import platform, tempfile
    d = diagnostics_data()
    tmp = Path(tempfile.gettempdir()) / f"orderspanel_diag_{secrets.token_hex(4)}.zip"
    try:
        counts = {}
        for t in ("orders", "clients", "users", "files", "tasks", "owner_log"):
            try: counts[t] = db().execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except sqlite3.Error: counts[t] = "?"
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("system.txt", "\n".join([
                f"Версия: {APP_VERSION}",
                f"Схема базы: {SCHEMA_VERSION}",
                f"ОС: {platform.platform()}",
                f"Python: {platform.python_version()}",
                f"Собрано в exe: {'да' if FROZEN else 'нет'}",
                f"Папка данных: {STORAGE_ROOT}",
            ]))
            zf.writestr("database.txt", "\n".join([
                f"Размер базы: {d['dbsize']}",
                f"Журнал: {d['journal']}",
                f"Целостность: {d['integrity']}",
                f"Свободно на диске: {d['free']}",
                "", "Записи:",
            ] + [f"{k}: {v}" for k, v in counts.items()]))
            zf.writestr("files.txt", "\n".join([
                f"Файлов проверено на диске: {d['scanned']}",
                f"Нет на диске: {len(d['missing'])}",
                f"Вне базы: {len(d['orphans'])}",
            ] + [f"НЕТ: {r['path']}" for r in d["missing"][:200]]))
            try:
                lines = (BASE / "app.log").read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
                zf.writestr("app.log", "\n".join(lines))
            except OSError:
                pass
        resp = send_file(tmp, as_attachment=True, download_name=f"OrdersPanel_diagnostics_{APP_VERSION}.zip")
    except Exception as e:
        tmp.unlink(missing_ok=True)
        flash(f"Не удалось собрать архив: {e}")
        return redirect(url_for("diagnostics_page"))
    resp.call_on_close(lambda: tmp.unlink(missing_ok=True))
    _t = threading.Timer(120, lambda: tmp.unlink(missing_ok=True)); _t.daemon = True; _t.start()
    return resp

# --- приём заявок: вебхук (Telegram/сайт) и публичная форма ---
def intake_token():
    t = kv_get("intake_token", "")
    if not t:
        t = secrets.token_urlsafe(18); kv_set("intake_token", t)
    return t

def intake_create(name, contact, title, desc="", deadline="", source="Заявка"):
    cid = None
    c = db().execute("SELECT id FROM clients WHERE name=?", (name,)).fetchone()
    if c: cid = c["id"]
    else:
        cur = db().execute("INSERT INTO clients(name,phone,notes,regular,created) VALUES(?,?,?,0,?)",
                           (name, contact, "Заявка", iso_now()))
        cid = cur.lastrowid
    full = desc + (f"\n\nКонтакт: {contact}" if contact else "")
    cur = db().execute("INSERT INTO orders(title,client,client_id,description,deadline,status,source,folder,created,created_iso,updated_at) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (title, name, cid, full, deadline, "Новый", source, "", iso_now(), iso_now(), iso_now()))
    oid = cur.lastrowid
    try: init_order_folder(oid, title)
    except OSError: pass
    try: search_index_order(get_order(oid))
    except Exception: pass
    push(f"📥 Новая заявка №{oid}: {name} — «{title}» ({contact})")
    audit("intake", "order", oid, note=source)
    return oid

@app.route("/intake/<token>", methods=["POST", "GET"])
def intake_webhook(token):
    if not secrets.compare_digest(token or "", intake_token()): abort(404)
    if request.method == "GET":
        return {"ok": True, "hint": "POST JSON: name, contact, title, description, deadline"}
    if not rate_limit("intake", 120, 3600):
        return {"ok": False, "error": "слишком много заявок"}, 429
    data = {}
    if request.is_json:
        data = request.get_json(silent=True) or {}
    else:
        data = request.form.to_dict()
    msg = data.get("message") or data.get("edited_message") or {}     # формат Telegram update
    if isinstance(msg, dict) and msg:
        if telegram_command(msg):                       # команды бота: /today, /tasks, /done, /status
            return {"ok": True, "command": True}
        frm = msg.get("from") or {}
        name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or (frm.get("username") or "Telegram")
        contact = ("@" + frm["username"]) if frm.get("username") else (frm.get("id") and "id " + str(frm["id"])) or "Telegram"
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if not text: return {"ok": False, "error": "empty"}, 400
        title = text.splitlines()[0][:120]
        oid = intake_create(name, contact, title, text, source="Telegram")
        return {"ok": True, "order": oid}
    name = (str(data.get("name") or "")).strip()[:120]
    contact = (str(data.get("contact") or "")).strip()[:200]
    title = (str(data.get("title") or "")).strip()[:200]
    if not name or not title:
        return {"ok": False, "error": "нужны name и title"}, 400
    deadline = str(data.get("deadline") or "").strip()[:10]
    if deadline:
        try: deadline = date.fromisoformat(deadline).isoformat()
        except ValueError: deadline = ""
    oid = intake_create(name, contact, title, str(data.get("description") or ""), deadline,
                        source=str(data.get("source") or "Заявка")[:40])
    return {"ok": True, "order": oid}

# ---------- 3.11: деньги, документы, поиск, заявки ----------
def rate_limit(kind, limit, seconds, ip=None):
    """Простой лимит по IP в БД: True — можно продолжать."""
    ip = ip or (request.remote_addr or "?")
    try:
        db().execute("DELETE FROM rate_events WHERE at<?",
                     ((datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),))
        since = (datetime.now() - timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")
        n = db().execute("SELECT COUNT(*) FROM rate_events WHERE kind=? AND ip=? AND at>?",
                         (kind, ip, since)).fetchone()[0]
        if n >= limit: return False
        db().execute("INSERT INTO rate_events(kind,ip,at) VALUES(?,?,?)", (kind, ip, iso_now()))
        db().commit()
        return True
    except sqlite3.Error:
        return True

def order_debt(o):
    return round(max(0.0, float(o["amount"] or 0) - float(order_paid(o["id"]) or 0)), 2)

# --- оплата по ссылке ---
def pay_token_days():
    try: days = int(cfg("PAY_LINK_DAYS", "30"))
    except (TypeError, ValueError): days = 30
    return days if days >= 1 else 30

def pay_token_expired(o):
    """Ссылка оплаты действует PAY_LINK_DAYS дней (по умолчанию 30)."""
    if not o["pay_token"]: return False
    at = _parse_iso(o["pay_token_at"] or "")
    if at is None: return False
    return datetime.now() > at + timedelta(days=pay_token_days())

def pay_token_until(o):
    at = _parse_iso(o["pay_token_at"] or "")
    if at is None: return fmt_date((datetime.now() + timedelta(days=pay_token_days())).date().isoformat())
    return fmt_date((at + timedelta(days=pay_token_days())).date().isoformat())

def ensure_pay_token(o, refresh=False):
    if o["pay_token"] and not refresh and not pay_token_expired(o): return o["pay_token"]
    t = secrets.token_urlsafe(16)
    db().execute("UPDATE orders SET pay_token=?, pay_token_at=? WHERE id=?", (t, iso_now(), o["id"])); db().commit()
    return t

@app.route("/order/<int:oid>/pay_new", methods=["POST"])
@manager_only
def order_pay_new(oid):
    o = get_order(oid) or abort(404)
    ensure_pay_token(o, refresh=True)
    audit("pay_link_new", "order", oid, note="выпущена новая ссылка на оплату")
    flash("Ссылка на оплату обновлена. Старая ссылка больше не действует.")
    return redirect(url_for("order", oid=oid) + "#paybox-" + str(oid))

def pay_link_url(o, amount):
    """Ссылка на оплату из настроек: {sum}, {order}, {no}, {title}."""
    tpl = str(load_settings().get("PAY_LINK_TEMPLATE") or cfg("PAY_LINK_TEMPLATE", "") or "").strip()
    if not tpl: return ""
    return (tpl.replace("{sum}", f"{amount:.2f}").replace("{order}", str(o["id"]))
               .replace("{no}", o["quote_no"] or str(o["id"]))
               .replace("{title}", o["title"] or ""))

def qr_png(text):
    """PNG с QR-кодом для ссылки оплаты. None, если библиотека qrcode не установлена."""
    try:
        import qrcode
        img = qrcode.make(text)
        buf = io.BytesIO(); img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None

@app.route("/pay/<token>/qr.png")
def pay_qr(token):
    o = db().execute("SELECT * FROM orders WHERE pay_token=?", (token,)).fetchone() or abort(404)
    if pay_token_expired(o): abort(410)
    amount = order_debt(o) or float(o["amount"] or 0)
    link = pay_link_url(o, amount)
    if not link: abort(404)
    data = qr_png(link)
    if not data: abort(503)
    resp = send_file(io.BytesIO(data), mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp

@app.route("/pay/<token>")
def pay_page(token):
    o = db().execute("SELECT * FROM orders WHERE pay_token=?", (token,)).fetchone() or abort(404)
    if pay_token_expired(o):
        return simple_page("Ссылка устарела", "<p>Срок ссылки на оплату истёк. Попросите студию прислать новую ссылку.</p>")
    amount = order_debt(o) or float(o["amount"] or 0)
    link = pay_link_url(o, amount)
    cl = get_client(o["client_id"]) if o["client_id"] else None
    paid = float(order_paid(o["id"]) or 0)
    body = (f"<p><b>Заказ №{o['id']}</b> · {_html.escape(o['title'])}</p>"
            f"<p>К оплате: <b style='font-size:22px'>{money(amount)}</b>"
            + (f" <span class='mute'>(оплачено {money(paid)} из {money(o['amount'] or 0)})</span>" if paid else "")
            + "</p>")
    if link:
        body += f"<p><a class='paybtn' href='{_html.escape(link, quote=True)}'>Оплатить онлайн</a></p>"
        body += (f"<p style='text-align:center'><img src='{url_for('pay_qr', token=token)}' "
                 "alt='QR-код для оплаты' width='220' height='220' "
                 "style='border:1px solid #e2e8f0;border-radius:10px;background:#fff;padding:8px'>"
                 "<br><span class='mute'>Наведите камеру телефона, чтобы открыть оплату</span></p>")
    else:
        body += ("<p class='mute'>Онлайн-оплата не подключена. Переведите сумму по реквизитам из счёта "
                 "и нажмите кнопку ниже.</p>")
    body += (f"<form method='post' action='{url_for('pay_report', token=token)}'>"
             f"<button>Я оплатил(а) {money(amount)}</button></form>"
             "<p class='mute'>Студия получит уведомление и подтвердит платёж.</p>")
    css = ("body{max-width:560px}.paybtn{display:inline-block;padding:12px 22px;background:#0f766e;color:#fff;"
           "border-radius:10px;text-decoration:none;font-weight:600}form{margin:18px 0}")
    return simple_page("Оплата заказа", body, css)

@app.route("/pay/<token>/report", methods=["POST"])
def pay_report(token):
    o = db().execute("SELECT * FROM orders WHERE pay_token=?", (token,)).fetchone() or abort(404)
    if pay_token_expired(o):
        return simple_page("Ссылка устарела", "<p>Срок ссылки на оплату истёк. Попросите студию прислать новую ссылку.</p>")
    if not rate_limit("pay_report", 5, 600):
        return simple_page("Оплата", "<p>Слишком много попыток. Попробуйте позже.</p>")
    amount = order_debt(o) or float(o["amount"] or 0)
    if amount <= 0:
        return simple_page("Оплата", "<p>Заказ уже оплачен. Спасибо!</p>")
    recent = db().execute("SELECT 1 FROM pay_links WHERE order_id=? AND reported>?",
                          (o["id"], (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"))).fetchone()
    if not recent:
        db().execute("INSERT INTO pay_links(order_id,token,amount,created,reported,note,who) VALUES(?,?,?,?,?,?,?) "
                     "ON CONFLICT(token) DO UPDATE SET order_id=excluded.order_id, amount=excluded.amount, "
                     "reported=excluded.reported, note=excluded.note, who=excluded.who",
                     (o["id"], token, amount, iso_now(), iso_now(), "клиент сообщил об оплате", "клиент"))
        db().execute("INSERT INTO payments(order_id,amount,note,who,created) VALUES(?,?,?,?,?)",
                     (o["id"], amount, "онлайн: сообщено клиентом", "клиент", iso_now()))
        db().commit()
        audit("payment_online", "order", o["id"], None, amount, note="клиент сообщил об оплате")
        push(f"💳 Клиент сообщил об оплате {money(amount)} по заказу №{o['id']} «{o['title']}»")
    return simple_page("Спасибо", f"<p>Спасибо! Мы получили сообщение об оплате {money(amount)}. "
                                    f"Студия свяжется с вами, если понадобится уточнение.</p>")

# --- акт и акт сверки ---
def act_number(o):
    if o["act_no"]: return o["act_no"]
    k = "act_seq:" + str(date.today().year)
    n = int(kv_get(k, "0") or 0) + 1
    kv_set(k, str(n))
    no = f"АКТ-{date.today().year}-{n:03d}"
    db().execute("UPDATE orders SET act_no=? WHERE id=?", (no, o["id"])); db().commit()
    return no

def pdf_table(title, subtitle, header, rows, totals=(), footer=()):
    """Простой PDF: заголовок, подзаголовок, таблица из (x, текст) и итоги."""
    import fitz
    font = _pdf_font()
    doc = fitz.open()
    st = {"page": doc.new_page(width=595, height=842), "y": 56, "font": "F0" if font else "helv"}
    if font:
        try: st["page"].insert_font(fontname="F0", fontfile=font)
        except Exception: st["font"] = "helv"
    def newpage():
        st["page"] = doc.new_page(width=595, height=842)
        st["y"] = 56
        if font:
            try: st["page"].insert_font(fontname="F0", fontfile=font)
            except Exception: st["font"] = "helv"
    def cell(s, x=50, size=9, gray=0.15):
        """Текст в текущей строке, без сдвига вниз (для ячеек таблицы)."""
        try:
            st["page"].insert_text((x, st["y"]), str(s)[:150], fontname=st["font"], fontsize=size, color=(gray, gray, gray))
        except Exception:
            st["page"].insert_text((x, st["y"]), str(s)[:100].encode("ascii", "replace").decode(), fontname="helv", fontsize=size)
    def put(s, size=10, x=50, gray=0.15, gap=1.6):
        if st["y"] > 790: newpage()
        cell(s, x, size, gray)
        st["y"] += size * gap
    put(title, 15)
    for s in subtitle: 
        if s: put(s, 9, gray=0.35, gap=1.45)
    st["y"] += 10
    st["page"].draw_line((50, st["y"]), (545, st["y"]), color=(0.8, 0.8, 0.8))
    st["y"] += 18
    if header:
        for x, s in header: cell(s, x, 8, 0.45)
        st["y"] += 16
        st["page"].draw_line((50, st["y"] - 6), (545, st["y"] - 6), color=(0.85, 0.85, 0.85))
    for r in rows:
        if st["y"] > 770: newpage()
        for x, s in r: cell(s, x)
        st["y"] += 9 * 1.9
    st["y"] += 6
    st["page"].draw_line((50, st["y"]), (545, st["y"]), color=(0.85, 0.85, 0.85))
    st["y"] += 16
    for s in totals: put(s, 12, x=390)
    for s in footer:
        st["y"] += 6; put(s, 9, gray=0.35)
    try: doc.subset_fonts()
    except Exception: pass
    data = doc.tobytes(); doc.close()
    return data

def act_pdf_bytes(o):
    info = company_info()
    cl = get_client(o["client_id"]) if o["client_id"] else None
    items, base, total, _ = quote_totals(o)
    amount = float(o["amount"] or 0) or total
    number = act_number(o)
    rows = []
    if items:
        for i in items:
            s = float(i["qty"] or 0) * float(i["price"] or 0)
            rows.append([(50, i["name"]), (380, f"{float(i['qty'] or 0):g}"), (440, money(i["price"])), (505, money(s))])
    else:
        rows.append([(50, f"Работы по заказу №{o['id']}: {o['title']}"), (380, "1"), (440, money(amount)), (505, money(amount))])
    return pdf_table(f"Акт выполненных работ № {number} от {date.today().strftime('%d.%m.%Y')}",
                     [info["name"] or "Исполнитель", info["inn"] and "ИНН: " + info["inn"],
                      "Заказчик: " + ((cl["name"] if cl else o["client"]) or "—"),
                      f"Основание: заказ №{o['id']} «{o['title']}»" + (f", срок {fmt_date(o['deadline'])}" if o["deadline"] else "")],
                     [(50, "Наименование"), (380, "Кол-во"), (440, "Цена"), (505, "Сумма")],
                     rows, ["Итого: " + money(amount)],
                     ["Услуги оказаны в полном объёме. Претензий по объёму и качеству нет.", info["sign"] or ""])

def reconcile_pdf_bytes(c, dfrom, dto):
    info = company_info()
    orders = db().execute("SELECT * FROM orders WHERE client_id=? AND archived=0 ORDER BY id", (c["id"],)).fetchall()
    pays = db().execute("SELECT p.*, o.title otitle FROM payments p JOIN orders o ON o.id=p.order_id "
                        "WHERE o.client_id=? AND date(p.created) BETWEEN date(?) AND date(?) ORDER BY p.created",
                        (c["id"], dfrom, dto)).fetchall()
    rows = []
    for o in orders:
        rows.append([(50, fmt_date(o["created_iso"] or o["created"])), (135, f"Заказ №{o['id']} {o['title']}"), (470, money(o["amount"] or 0)), (520, "")])
    for p in pays:
        rows.append([(50, fmt_date(p["created"])), (135, f"Оплата по заказу №{p['order_id']} {p['otitle']}"), (470, ""), (520, money(p["amount"]))])
    total_o = sum(float(o["amount"] or 0) for o in orders)
    total_p = sum(float(p["amount"] or 0) for p in pays)
    balance = total_o - total_p
    return pdf_table(f"Акт сверки взаиморасчётов с {c['name']}",
                     [f"Период: {fmt_date(dfrom)} — {fmt_date(dto)}", "Исполнитель: " + (info["name"] or "—")],
                     [(50, "Дата"), (135, "Документ"), (470, "Начислено"), (520, "Оплачено")],
                     rows, [f"Начислено: {money(total_o)}", f"Оплачено: {money(total_p)}",
                            f"Задолженность: {money(balance)}"],
                     ["Сверка составлена по данным панели заказов.", info["sign"] or ""])

@app.route("/order/<int:oid>/act.pdf")
@manager_only
def act_pdf(oid):
    o = get_order(oid)
    try: data = act_pdf_bytes(o)
    except Exception as ex:
        flash(f"Не удалось собрать акт: {ex}"); return redirect(url_for("order", oid=oid))
    return send_file(io.BytesIO(data), mimetype="application/pdf", as_attachment=True,
                     download_name=f"Акт_{o['act_no'] or o['id']}.pdf")

@app.route("/client/<int:cid>/reconcile.pdf")
@manager_only
def reconcile_pdf(cid):
    c = get_client(cid) or abort(404)
    dto = (request.args.get("to") or date.today().isoformat())[:10]
    dfrom = (request.args.get("from") or (date.today().replace(month=1, day=1)).isoformat())[:10]
    try: data = reconcile_pdf_bytes(c, dfrom, dto)
    except Exception as ex:
        flash(f"Не удалось собрать акт сверки: {ex}"); return redirect(url_for("client", cid=cid))
    return send_file(io.BytesIO(data), mimetype="application/pdf", as_attachment=True,
                     download_name=f"Сверка_{cid}.pdf")

def _late_days(o):
    """Сколько дней прошло после срока заказа. None — срока нет или он не в ISO."""
    try: return (date.today() - date.fromisoformat(o["deadline"])).days
    except (TypeError, ValueError): return None

@app.route("/documents")
@manager_only
def documents_page():
    rows = db().execute("SELECT o.*, c.name cname FROM orders o LEFT JOIN clients c ON c.id=o.client_id "
                        "WHERE o.archived=0 ORDER BY o.id DESC").fetchall()
    debts = sorted(((o, order_debt(o)) for o in rows), key=lambda x: (-x[1], x[0]["id"]))
    total_debt = sum(d for _, d in debts if d > 0)
    debtors = sum(1 for _, d in debts if d > 0)
    overdue = sum(1 for o, d in debts if d > 0 and (_late_days(o) or 0) > 0)
    body = ("<div class='kpi'><div><span>Долг всего</span><b style='color:" +
            ("var(--warn)" if total_debt > 0 else "inherit") + "'>" + money(total_debt) +
            "</b></div><div><span>Должников</span><b>" + str(debtors) +
            "</b></div><div><span>Просрочено по сроку</span><b style='color:" +
            ("var(--warn)" if overdue else "inherit") + "'>" + str(overdue) +
            "</b></div><div><span>КП и счета</span><b>" + str(sum(1 for o in rows if o["quote_no"])) +
            "</b></div><div><span>Актов</span><b>" + str(sum(1 for o in rows if o["act_no"])) +
            "</b></div></div>"
            "<p class='mute'>Долг — сумма заказа минус оплаты. «Просрочено» — срок заказа прошёл, а долг остался.</p>"
            "<table><tr><th>№</th><th>Заказ</th><th>Клиент</th><th>КП/счёт</th><th>Акт</th><th>Сумма</th><th>Оплачено</th><th>Долг</th><th>Просрочка</th><th></th></tr>")
    for o, debt in debts:
        days = _late_days(o)
        od = f"{days} дн." if debt > 0 and days and days > 0 else "—"
        remind = f" · <a href='{url_for('order', oid=o['id'])}#msg'>Напомнить</a>" if debt > 0 else ""
        body += (f"<tr><td>{o['id']}</td><td><a href='{url_for('order', oid=o['id'])}'>{_html.escape(o['title'])}</a></td>"
                 f"<td>{_html.escape(o['cname'] or o['client'] or '—')}</td>"
                 f"<td>{_html.escape(o['quote_no'] or '—')}</td><td>{_html.escape(o['act_no'] or '—')}</td>"
                 f"<td>{money(o['amount'] or 0)}</td><td>{money(order_paid(o['id']))}</td>"
                 f"<td style='color:{'var(--warn)' if debt > 0 else 'inherit'}'>{money(debt)}</td>"
                 f"<td style='color:{'var(--warn)' if od != '—' else 'inherit'}'>{od}</td>"
                 f"<td><a href='{url_for('quote_page', oid=o['id'])}'>КП</a> · <a href='{url_for('act_pdf', oid=o['id'])}'>Акт</a>{remind}</td></tr>")
    body += "</table>"
    return render("documents", docs_html=body)

# --- поиск (FTS5 с запасным LIKE) ---
def fts_ok():
    """Есть ли FTS5-таблица orders_fts (в редких сборках SQLite её нет)."""
    try:
        db().execute("SELECT rowid FROM orders_fts LIMIT 1").fetchall()
        return True
    except sqlite3.Error:
        return False

def search_index_order(o):
    if not fts_ok(): return
    try:
        db().execute("DELETE FROM orders_fts WHERE rowid=?", (o["id"],))
        db().execute("INSERT INTO orders_fts(rowid,title,body) VALUES(?,?,?)",
                     (o["id"], o["title"] or "",
                      " ".join(str(x or "") for x in (o["description"], o["client"]))))
        db().commit()
    except sqlite3.Error: pass

def search_reindex():
    """Доиндексирует новые заказы и убирает архивные, не перестраивая всё каждый раз."""
    if not fts_ok(): return
    try:
        db().execute("DELETE FROM orders_fts WHERE rowid NOT IN (SELECT id FROM orders WHERE archived=0)")
        have = {r[0] for r in db().execute("SELECT rowid FROM orders_fts").fetchall()}
        for o in db().execute("SELECT * FROM orders WHERE archived=0").fetchall():
            if o["id"] not in have: search_index_order(o)
    except sqlite3.Error: pass

def search_rows(q, limit=40):
    """Поиск по заказам, клиентам, файлам и сообщениям."""
    items = []
    mgr = can_view_all()
    if fts_ok():
        words = re.findall(r"[\w\-]+", q, re.UNICODE)[:6]
        if words:
            match = " ".join(w + "*" for w in words)
            try:
                sql = ("SELECT o.* FROM orders_fts f JOIN orders o ON o.id=f.rowid "
                       "WHERE orders_fts MATCH ? AND o.archived=0" + ("" if mgr else " AND o.assignee_id=?") +
                       " ORDER BY rank LIMIT ?")
                args = [match] + ([] if mgr else [g.user["id"]]) + [limit]
                for o in db().execute(sql, args).fetchall():
                    items.append({"label": f"№{o['id']} {o['title']}", "hint": "заказ · " + (o["client"] or ""),
                                  "url": url_for("order", oid=o["id"])})
            except sqlite3.Error:
                pass
    if not items:
        like = f"%{q}%"
        sql = "SELECT * FROM orders WHERE archived=0 AND (title LIKE ? OR description LIKE ? OR client LIKE ?)"
        args = [like, like, like]
        if not mgr: sql += " AND assignee_id=?"; args.append(g.user["id"])
        for o in db().execute(sql + " ORDER BY id DESC LIMIT ?", args + [limit]).fetchall():
            items.append({"label": f"№{o['id']} {o['title']}", "hint": "заказ · " + (o["client"] or ""),
                          "url": url_for("order", oid=o["id"])})
    like = f"%{q}%"
    if mgr:
        for c in db().execute("SELECT * FROM clients WHERE name LIKE ? OR phone LIKE ? OR email LIKE ? LIMIT 10",
                              (like, like, like)).fetchall():
            items.append({"label": c["name"], "hint": "клиент · " + (c["phone"] or c["email"] or ""),
                          "url": url_for("client", cid=c["id"])})
    own_sql, own_args = ("", []) if mgr else (" AND o.assignee_id=?", [g.user["id"]])
    for f in db().execute("SELECT f.*, o.title otitle FROM files f JOIN orders o ON o.id=f.order_id "
                          "WHERE f.name LIKE ?" + own_sql + " ORDER BY f.id DESC LIMIT 10", [like] + own_args).fetchall():
        items.append({"label": f["name"], "hint": f"файл · заказ №{f['order_id']}",
                      "url": url_for("order", oid=f["order_id"]) + f"#sec-{f['kind']}"})
    for m in db().execute("SELECT m.*, o.title otitle FROM messages m JOIN orders o ON o.id=m.order_id "
                          "WHERE m.text LIKE ?" + own_sql + " ORDER BY m.id DESC LIMIT 10", [like] + own_args).fetchall():
        items.append({"label": m["text"][:90], "hint": f"сообщение · заказ №{m['order_id']} {m['otitle']}",
                      "url": url_for("order", oid=m["order_id"])})
    return items

@app.route("/search")
def search_page():
    if not g.user: return redirect(url_for("login"))
    q = (request.args.get("q") or "").strip()
    sync_all(4)
    search_reindex()
    items = search_rows(q) if len(q) >= 2 else []
    body = f"<form method='get' class='row'><input name='q' value='{_html.escape(q)}' placeholder='Заказ, клиент, файл, сообщение' autofocus><button style='flex:none'>Найти</button></form>"
    if q and len(q) < 2: body += "<p class='mute'>Введите хотя бы два символа.</p>"
    elif q and not items: body += f"<p class='mute'>По запросу «{_html.escape(q)}» ничего не найдено.</p>"
    elif items:
        body += f"<p class='mute'>Найдено: {len(items)}</p><div class='box'><table><tr><th>Найдено</th><th>Где</th></tr>"
        for it in items:
            body += (f"<tr><td><a href='{it['url']}'>{_html.escape(it['label'])}</a></td>"
                     f"<td class='mute'>{_html.escape(it['hint'])}</td></tr>")
        body += "</table></div>"
    return simple_page("Поиск", body, "input{width:100%}")

# --- импорт и экспорт Excel ---
def xlsx_bytes(header, rows, sheet="Данные"):
    """Минимальный XLSX без внешних библиотек (inline-строки, один лист)."""
    def col(i):
        s = ""
        while i >= 0:
            s = chr(65 + i % 26) + s; i = i // 26 - 1
        return s
    def esc(v):
        return (str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))
    out = []
    for ri, row in enumerate([header] + list(rows), start=1):
        cells = []
        for ci, v in enumerate(row):
            ref = f"{col(ci)}{ri}"
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{esc(v)}</t></is></c>')
        out.append(f'<row r="{ri}">' + "".join(cells) + "</row>")
    sheet_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                 '<sheetData>' + "".join(out) + '</sheetData></worksheet>')
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '</Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{esc(sheet)[:31]}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '</Relationships>',
        "xl/worksheets/sheet1.xml": sheet_xml,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items(): zf.writestr(name, data)
    return buf.getvalue()

def xlsx_response(header, rows, name):
    return send_file(io.BytesIO(xlsx_bytes(header, rows)),
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     as_attachment=True, download_name=name)

@app.route("/export/xlsx/<kind>")
@manager_only
def export_xlsx(kind):
    if kind == "orders":
        rows = [(o["id"], o["title"], o["client"] or "", o["status"], o["deadline"] or "", o["created"] or "",
                 float(o["amount"] or 0), float(order_paid(o["id"]) or 0)) for o in
                db().execute("SELECT * FROM orders ORDER BY id DESC").fetchall()]
        return xlsx_response(["№", "Заказ", "Клиент", "Статус", "Срок", "Создан", "Сумма", "Оплачено"], rows, "orders.xlsx")
    if kind == "payments":
        rows = [(p["id"], p["order_id"], p["otitle"], float(p["amount"] or 0), p["note"] or "",
                 p["who"] or "", p["created"] or "") for p in
                db().execute("SELECT p.*, o.title otitle FROM payments p JOIN orders o ON o.id=p.order_id ORDER BY p.id DESC").fetchall()]
        return xlsx_response(["ID", "Заказ", "Название", "Сумма", "Примечание", "Кто", "Когда"], rows, "payments.xlsx")
    if kind == "clients":
        rows = [(c["id"], c["name"], c["phone"] or "", c["email"] or "", c["telegram"] or "",
                 c["whatsapp"] or "", c["notes"] or "") for c in db().execute("SELECT * FROM clients ORDER BY name").fetchall()]
        return xlsx_response(["ID", "Имя", "Телефон", "E-mail", "Telegram", "WhatsApp", "Заметки"], rows, "clients.xlsx")
    if kind == "documents":
        rows = [(o["id"], o["title"], o["client"] or "", o["quote_no"] or "", o["act_no"] or "",
                 float(o["amount"] or 0), float(order_paid(o["id"]) or 0)) for o in
                db().execute("SELECT * FROM orders WHERE archived=0 ORDER BY id DESC").fetchall()]
        return xlsx_response(["№", "Заказ", "Клиент", "КП/счёт", "Акт", "Сумма", "Оплачено"], rows, "documents.xlsx")
    abort(404)

@app.route("/export/full")
@manager_only
def export_full():
    """Полный архив для переноса: база, ключ, настройки и файлы заказов."""
    import tempfile
    tmp = Path(tempfile.gettempdir()) / f"OrdersPanel_full_{datetime.now():%Y%m%d_%H%M%S}.zip"
    snap = tmp.with_suffix(".db")
    skip = {"backups", "updates", "Корзина", "__pycache__"}
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            if DB_PATH.exists():
                _db_snapshot(snap)
                zf.write(snap, "orders.db")
            if KEY_PATH.exists(): zf.write(KEY_PATH, "secret.key")
            if SETTINGS.exists(): zf.write(SETTINGS, "settings.json")
            for p in STORAGE_ROOT.rglob("*"):
                if p.is_dir() or p == DB_PATH: continue
                rel = p.relative_to(STORAGE_ROOT)
                if rel.parts and rel.parts[0] in skip: continue
                zf.write(p, str(Path("storage") / rel))
            zf.writestr("ПРОЧТИ_МЕНЯ.txt",
                        "Полный архив OrdersPanel версии " + APP_VERSION + ".\n\n"
                        "1. Распакуйте архив в постоянную папку, например D:/Заказы.\n"
                        "2. Запустите программу. На странице входа откройте «Папка хранилища» и укажите папку storage из архива.\n"
                        "3. Войдите со старым логином и паролем: пользователи и заказы уже в базе.\n\n"
                        "Файл secret.key нужен для расшифровки старых данных — не удаляйте его.\n")
        resp = send_file(tmp, as_attachment=True, download_name=f"OrdersPanel_full_{APP_VERSION}.zip")
    except Exception as e:
        tmp.unlink(missing_ok=True)
        flash(f"Не удалось собрать полный архив: {e}")
        return redirect(url_for("import_page"))
    finally:
        snap.unlink(missing_ok=True)
    resp.call_on_close(lambda: tmp.unlink(missing_ok=True))
    _t = threading.Timer(600, lambda: tmp.unlink(missing_ok=True)); _t.daemon = True; _t.start()
    return resp

@app.route("/import", methods=["GET", "POST"])
@manager_only
def import_page():
    if request.method == "POST":
        kind = request.form.get("kind", "clients")
        f = request.files.get("file")
        if not f or not f.filename: flash("Выберите CSV-файл"); return redirect(url_for("import_page"))
        raw = f.read()
        text = ""
        for enc in ("utf-8-sig", "cp1251"):
            try: text = raw.decode(enc); break
            except UnicodeDecodeError: pass
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if len(lines) < 2: flash("В файле нет строк с данными"); return redirect(url_for("import_page"))
        delim = ";" if lines[0].count(";") >= lines[0].count(",") else ","
        import csv
        rows = list(csv.reader(lines, delimiter=delim))
        header = [h.strip().lower() for h in rows[0]]
        def get(row, *names):
            for n in names:
                if n in header:
                    i = header.index(n)
                    if i < len(row): return row[i].strip()
            return ""
        added = skipped = 0
        for row in rows[1:]:
            if not any(x.strip() for x in row): continue
            if kind == "clients":
                name = get(row, "имя", "name", "клиент", "фио")
                if not name: skipped += 1; continue
                if db().execute("SELECT 1 FROM clients WHERE name=?", (name,)).fetchone(): skipped += 1; continue
                db().execute("INSERT INTO clients(name,phone,email,telegram,whatsapp,notes,created) VALUES(?,?,?,?,?,?,?)",
                             (name, get(row, "телефон", "phone"), get(row, "e-mail", "email", "почта"),
                              get(row, "telegram", "тг"), get(row, "whatsapp", "ва"), get(row, "заметки", "notes"), now()))
                added += 1
            else:
                title = get(row, "заказ", "title", "название") or get(row, "title")
                if not title: skipped += 1; continue
                cname = get(row, "клиент", "client")
                cid = None
                if cname:
                    c = db().execute("SELECT id FROM clients WHERE name=?", (cname,)).fetchone()
                    cid = c["id"] if c else db().execute("INSERT INTO clients(name,created) VALUES(?,?)",
                                                         (cname, now())).lastrowid
                amt = get(row, "сумма", "amount").replace(",", ".").replace(" ", "")
                try: amount = float(amt or 0)
                except ValueError: amount = 0
                cur = db().execute("INSERT INTO orders(title,client,client_id,description,deadline,status,source,folder,created,created_iso,amount,updated_at) "
                                   "VALUES(?,?,?,?,?,'Новый','Импорт','',?,?,?,?)",
                                   (title, cname, cid, get(row, "описание", "description"), get(row, "срок", "deadline"),
                                    now(), iso_now(), amount, iso_now()))
                try: init_order_folder(cur.lastrowid, title)
                except OSError: pass
                added += 1
        db().commit(); flash(f"Импорт завершён: добавлено {added}, пропущено {skipped}")
        return redirect(url_for("import_page"))
    return render("import")

# --- загрузка исполнителей ---
@app.route("/workload")
@manager_only
def workload_page():
    users = db().execute("SELECT * FROM users WHERE role IN ('executor','manager') ORDER BY full_name").fetchall()
    since = (date.today() - timedelta(days=30)).isoformat()
    body = ("<p class='mute'>Активные заказы и задачи по сотрудникам. Часы — по таймерам за 30 дней.</p>"
            "<table><tr><th>Сотрудник</th><th>Активных заказов</th><th>Просрочено</th><th>Открытых задач</th><th>Часы (30 дн.)</th><th>Загрузка</th></tr>")
    data = []
    for u in users:
        active = db().execute("SELECT COUNT(*) FROM orders WHERE archived=0 AND status<>'Выполнен' AND assignee_id=?", (u["id"],)).fetchone()[0]
        late = db().execute("SELECT COUNT(*) FROM orders WHERE archived=0 AND status<>'Выполнен' AND assignee_id=? "
                            "AND deadline<>'' AND deadline<?", (u["id"], date.today().isoformat())).fetchone()[0]
        tasks = db().execute("SELECT COUNT(*) FROM tasks WHERE status NOT IN ('Выполнена','Отменена') AND (assignee_id=? OR created_by=?)",
                             (u["id"], u["id"])).fetchone()[0]
        sec = db().execute("SELECT COALESCE(SUM(t.timer_seconds),0) FROM tasks t JOIN orders o ON o.id=t.order_id "
                           "WHERE t.assignee_id=? AND (o.updated_at>=? OR o.updated_at IS NULL)", (u["id"], since)).fetchone()[0] or 0
        data.append((u, active, late, tasks, float(sec) / 3600))
    peak = max([d[1] for d in data] + [1])
    for u, active, late, tasks, hours in data:
        pct = min(100, round(active / peak * 100))
        body += (f"<tr><td><b>{_html.escape(u['full_name'])}</b> <span class='mute'>{ROLES.get(u['role'], '')}</span></td>"
                 f"<td>{active}</td><td style='color:{'var(--warn)' if late else 'inherit'}'>{late}</td><td>{tasks}</td>"
                 f"<td>{hours:.1f}</td><td><div class='bars'><div class='barrow'><i style='width:{max(3, pct)}%'></i></div></div></td></tr>")
    body += "</table>"
    return render("workload", wl_html=body)

# --- автоматические уведомления клиенту по статусу ---
def auto_notify_enabled():
    st = load_settings()
    on = str(st.get("AUTO_NOTIFY", "0")) == "1"
    statuses = [s.strip() for s in str(st.get("AUTO_NOTIFY_STATUSES", "На проверке,Выполнен")).split(",") if s.strip()]
    return on, statuses

def offsite_copy(zip_path):
    """Копия снимка во внешнюю/облачную папку (настройка BACKUP_CLOUD_DIR)."""
    dest = str(load_settings().get("BACKUP_CLOUD_DIR") or cfg("BACKUP_CLOUD_DIR", "") or "").strip()
    if not dest: return
    d = Path(dest)
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(zip_path, d / Path(zip_path).name)
    for old in sorted(d.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)[30:]:
        old.unlink(missing_ok=True)

def auto_debt_reminders():
    """Напоминание клиенту о долге — не чаще раза в 7 дней на заказ."""
    if str(load_settings().get("AUTO_REMIND_DEBT", "0")) != "1": return
    for o in db().execute("SELECT * FROM orders WHERE archived=0 AND amount>0").fetchall():
        if order_debt(o) <= 0: continue
        cl = get_client(o["client_id"]) if o["client_id"] else None
        if not cl or not (cl["email"] or "").strip(): continue
        last = kv_get("debt_remind:" + str(o["id"]), "")
        if last:
            try:
                if (datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).days < 7: continue
            except ValueError: pass
        try:
            ok, _, _ = client_notify(o, "auto:debt", message_templates(o)["debt"], "email")
            if ok: kv_set("debt_remind:" + str(o["id"]), iso_now())
        except Exception: pass

def auto_notify_order(o, old, new):
    """Письмо клиенту при смене статуса (только если включено в настройках)."""
    on, statuses = auto_notify_enabled()
    if not on or not new or new == old or new not in statuses: return
    cl = get_client(o["client_id"]) if o["client_id"] else None
    if not cl or not (cl["email"] or "").strip(): return
    tpl = message_templates(o)
    if new == "На проверке":
        text = tpl.get("approve") or ""
    elif new == "Выполнен":
        text = tpl.get("ready") or ""
    else:
        text = ""
    if not text:
        text = f"Здравствуйте! Статус заказа №{o['id']} «{o['title']}»: {new}."
    try: client_notify(o, "auto:" + new, text, "email")
    except Exception: pass

# --- команды Telegram-бота (через тот же вебхук) ---
def telegram_send(chat_id, text):
    token = cfg("TELEGRAM_BOT_TOKEN", "")
    if not token or not chat_id: return False
    try:
        from urllib.parse import urlencode
        from urllib.request import Request, urlopen
        data = urlencode({"chat_id": chat_id, "text": text[:4000]}).encode()
        urlopen(Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data), timeout=15).read()
        return True
    except Exception:
        return False

def telegram_command(msg):
    """Команды из Telegram. Обрабатываются только для chat_id из настроек."""
    text = (msg.get("text") or "").strip()
    if not text.startswith("/"): return False
    chat = str((msg.get("chat") or {}).get("id") or "")
    allowed = str(cfg("TELEGRAM_CHAT_ID", "") or "").strip()
    if not allowed or chat != allowed:
        telegram_send(chat, "Нет доступа. Укажите chat_id этого чата в настройках панели.")
        return True
    parts = text.split()
    cmd = parts[0].split("@")[0].lower()
    today = date.today().isoformat()
    if cmd in ("/start", "/help"):
        telegram_send(chat, "Команды:\n/today — сроки на сегодня и просроченные\n/tasks — открытые задачи\n"
                            "/done 12 — выполнить задачу №12\n/status 5 В работе — сменить статус заказа\n/help — эта справка")
    elif cmd == "/today":
        rows = db().execute("SELECT id,title,deadline,status FROM orders WHERE archived=0 AND status<>'Выполнен' "
                            "AND deadline<>'' AND deadline<=? ORDER BY deadline", (today,)).fetchall()
        lines = [f"№{o['id']} {o['title']} — {o['deadline']} ({o['status']})" for o in rows[:25]]
        telegram_send(chat, "⏰ Сроки:\n" + ("\n".join(lines) if lines else "На сегодня и просроченных нет."))
    elif cmd == "/tasks":
        rows = db().execute("SELECT t.id,t.title,t.due,t.order_id FROM tasks t WHERE t.status NOT IN ('Выполнена','Отменена') "
                            "ORDER BY t.due<>'', t.due LIMIT 25").fetchall()
        lines = [f"#{t['id']} {t['title']} (заказ №{t['order_id']}" + (f", до {t['due']}" if t["due"] else "") + ")" for t in rows]
        telegram_send(chat, "📋 Открытые задачи:\n" + ("\n".join(lines) if lines else "Задач нет."))
    elif cmd == "/done" and len(parts) > 1 and parts[1].lstrip("#").isdigit():
        tid = int(parts[1].lstrip("#"))
        t = db().execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        if not t: telegram_send(chat, f"Задача #{tid} не найдена.")
        else:
            db().execute("UPDATE tasks SET status='Выполнена', updated=? WHERE id=?", (iso_now(), tid)); db().commit()
            audit("task_status", "task", tid, t["status"], "Выполнена", note="Telegram")
            telegram_send(chat, f"✔ Задача #{tid} «{t['title']}» выполнена.")
    elif cmd == "/status" and len(parts) > 2 and parts[1].lstrip("#").isdigit():
        oid = int(parts[1].lstrip("#")); status = " ".join(parts[2:]).strip()
        o = db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not o: telegram_send(chat, f"Заказ №{oid} не найден.")
        elif status not in STATUSES: telegram_send(chat, "Статусы: " + ", ".join(STATUSES))
        else:
            db().execute("UPDATE orders SET status=?, updated_at=? WHERE id=?", (status, iso_now(), oid)); db().commit()
            audit("status", "order", oid, o["status"], status, note="Telegram")
            auto_notify_order(o, o["status"], status)
            telegram_send(chat, f"Заказ №{oid}: {status}")
    else:
        telegram_send(chat, "Не понял команду. /help — список команд.")
    return True

# --- уведомление в браузере о новых событиях ---
@app.route("/api/notif")
def api_notif():
    if not g.user: return {"n": 0, "title": ""}
    try: sync_notifications(g.user)
    except Exception: pass
    n = db().execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND read=0", (g.user["id"],)).fetchone()[0]
    last = db().execute("SELECT title FROM notifications WHERE user_id=? AND read=0 ORDER BY id DESC LIMIT 1",
                        (g.user["id"],)).fetchone()
    return {"n": n, "title": last["title"] if last else ""}

# ---------- оформление ----------
PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="csrf" content="{{ csrf_token() }}"><title>{{ (section ~ ' — ') if section }}Панель заказов</title>
<link rel="manifest" href="/manifest.webmanifest"><meta name="theme-color" content="#232629">
<link rel="icon" href="/icon-192.png" sizes="192x192" type="image/png">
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
.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}.filters input:not([type=checkbox]):not([type=radio]),.filters select{width:auto;flex:1;min-width:140px}.filters button{margin:0;flex:none}.filters a{align-self:center;font-size:13px}.filters .chk{flex:0 0 auto;min-width:0}.filters .chk input[type=checkbox]{flex:none;min-width:0;width:46px}
.stform{display:flex;gap:4px;align-items:center;margin-top:6px}.stform select{width:auto;padding:3px 6px;font-size:12px}.stform button{margin:0;padding:3px 8px;font-size:12px}
.nf a{display:inline-block;color:var(--mute);white-space:nowrap}.nf a{margin-right:8px}.nf a:hover{color:var(--accent)}
.dlg{border:1px solid var(--line);border-radius:var(--radius);padding:20px;background:var(--panel);color:var(--ink);width:min(460px,92vw);max-height:90vh;overflow:auto;box-shadow:var(--shadow-lg)}
.dlg::backdrop{background:rgba(0,0,0,.45)}
.dlg form{margin:0}.dlg .dlg-h{display:flex;align-items:center;gap:10px;margin-bottom:4px}.dlg .dlg-h h2{margin:0}
.dlg-x{margin:0 0 0 auto;padding:3px 9px;background:transparent;color:var(--mute);border:1px solid var(--line);font-weight:400}
.client-info{display:none;margin:6px 0 10px;padding:8px;border:1px solid var(--line);border-radius:6px;font-size:13px}.client-info a{font-size:12px}
.tabs .newbtn{margin:0 0 0 auto;padding:6px 12px;font-size:14px}
.grid{display:grid;grid-template-columns:1fr 340px;gap:24px;align-items:start}.grid>div{min-width:0}
.grid.one{grid-template-columns:1fr}
@media(max-width:860px){.grid{grid-template-columns:1fr}}
.box{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:20px;margin-bottom:20px;box-shadow:var(--shadow)}
.box h2{font-size:17px;margin:0 0 14px;font-weight:600;letter-spacing:-.01em}
.paybox{padding:0}.paybox>summary{list-style:none;cursor:pointer;padding:20px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}.paybox>summary::-webkit-details-marker{display:none}.paybox>summary h2{margin:0}.paybox-summeta{margin-left:auto;font-size:13px}.paybox[open]>summary{border-bottom:1px solid var(--line)}.paybox-body{padding:16px 20px 20px}.paybox>summary::after{content:'▾';font-size:14px;color:var(--mute);transition:transform .15s}.paybox:not([open])>summary::after{transform:rotate(-90deg)}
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
.ph[hidden],.ini[hidden]{display:none!important}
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
.drawer .d-link{display:block;width:100%;padding:11px 20px;text-align:left;background:none;border:0;color:var(--ink);font:inherit;cursor:pointer}.drawer .d-link:hover{background:var(--bg)}
@media(prefers-reduced-motion:reduce){.drawer,.scrim{transition:none}}
.crumb{border-left:1px solid var(--line);padding-left:16px;font-size:17px}.crumb b{color:var(--accent)}
.pfmenu{position:relative;align-self:center}
.pfbtn{margin:0;padding:6px 12px;background:transparent;color:var(--ink);border:1px solid var(--line);font-weight:600;display:flex;gap:6px;align-items:center;cursor:pointer}
.pfbtn:hover{background:var(--bg)}
.pfpanel{position:absolute;right:0;top:calc(100% + 6px);min-width:230px;background:var(--panel);border:1px solid var(--line);border-radius:6px;box-shadow:0 6px 20px rgba(0,0,0,.2);z-index:30;padding:6px 0}
.pfpanel[hidden]{display:none}
.pfpanel a{display:flex;justify-content:space-between;gap:16px;padding:9px 16px;color:var(--ink)}.pfpanel a:hover{background:var(--bg);text-decoration:none}
.badge{display:inline-block;min-width:22px;padding:0 7px;border-radius:11px;background:var(--line);color:var(--ink);font-size:12px;font-weight:600;text-align:center;line-height:20px}
.badge.warn{background:var(--warn);color:var(--accent-ink)}.badge.ok{background:var(--accent);color:var(--accent-ink)}.badge.portfolio{background:var(--soon);color:var(--accent-ink);text-decoration:none;white-space:nowrap}
.hpill{display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border-radius:999px;font-size:13px;font-weight:600;white-space:nowrap;text-decoration:none;color:var(--ink);background:linear-gradient(180deg,#373c42,#282c30);border:1px solid rgba(255,255,255,.07);box-shadow:var(--raise)}
.hpill:hover{background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 14px rgba(47,168,255,.18)}
.hpill.late{color:#ff9a9a;border-color:rgba(255,90,90,.35);box-shadow:var(--raise),0 0 14px rgba(255,70,70,.18)}
.hpill.late:hover{background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 16px rgba(255,70,70,.28)}
.hpill.soon{color:var(--soon);border-color:rgba(255,196,0,.3);box-shadow:var(--raise),0 0 14px rgba(255,196,0,.15)}
.hpill.soon:hover{background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 16px rgba(255,196,0,.25)}
.pfc{font-size:13px;white-space:nowrap}.pfc.ok{color:var(--accent)}.pfc.no{color:var(--warn)}
.ovbox{overflow:visible}
@media(max-width:700px){main{padding:12px}.box{padding:12px}header{padding:10px 12px;gap:8px}.me{display:none}.crumb{padding-left:8px;font-size:14px}.ovbox{overflow-x:auto}.pfpanel{min-width:0;max-width:92vw}.taskpop{min-width:0;max-width:92vw}.dlg{width:94vw;padding:14px}.row{flex-direction:column}.inline{flex-wrap:wrap}.filters input,.filters select{min-width:0;flex:1 1 100%}.fhead{flex-direction:column;align-items:stretch}.ftools{margin-left:0;justify-content:flex-start}.thumbs img{height:90px}.smp{width:84px;height:100px}.taskbtn{padding:5px 10px;font-size:13px}.box table{min-width:0} .box{overflow-x:auto}.th-wrap{overflow-x:auto}.paybox>summary{padding:14px}.paybox-body{padding:12px 14px 14px}}
@media(max-width:480px){main{padding:8px}header h1{font-size:16px}.crumb{font-size:13px}table{font-size:12px}th,td{padding:6px 4px}.box{padding:10px}.narrow{margin:20px auto}.tabs .tab{padding:5px 9px;font-size:13px}.badge{font-size:11px}.pfbtn{padding:5px 9px;font-size:13px}}
@media(max-width:700px){.kpi{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.kpi>div{min-width:0}input,select,textarea{font-size:16px}button{min-height:40px}.tabs{flex-wrap:nowrap;overflow-x:auto}.taskpop{position:fixed!important;left:8px!important;right:8px!important;top:auto!important;bottom:8px;width:auto!important;max-width:none!important;max-height:72vh}.grid{gap:14px}}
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
/* ===== Тёмный неон: палитра и все элементы управления ===== */
:root{--bg:#232629;--panel:#2b2f33;--ink:#e9eef4;--mute:#8e9aa7;--line:#3a4046;--accent:#2fa8ff;--accent-2:#00d4ff;--accent-ink:#06131b;--warn:#ff7a7a;--warn-bg:#3b2125;--soon:#ffc24b;--soon-bg:#3a2f19;--radius:18px;--radius-sm:12px;--shadow:8px 8px 20px rgba(0,0,0,.45),-6px -6px 16px rgba(255,255,255,.03);--shadow-lg:16px 16px 38px rgba(0,0,0,.55),-8px -8px 22px rgba(255,255,255,.035);--ring:0 0 0 3px rgba(47,168,255,.3);--in:inset 5px 5px 12px rgba(0,0,0,.5),inset -3px -3px 8px rgba(255,255,255,.035);--glow:0 0 16px rgba(47,168,255,.45);--raise:4px 4px 10px rgba(0,0,0,.5),-3px -3px 8px rgba(255,255,255,.04);--blue:linear-gradient(165deg,#43bdff,#0b8dff)}
html{color-scheme:dark}
body{background:radial-gradient(1100px 560px at 12% -12%,#353b41 0%,#232629 58%,#1b1e21 100%) fixed #232629;color:var(--ink)}
::selection{background:rgba(47,168,255,.35)}
::-webkit-scrollbar{width:10px;height:10px}::-webkit-scrollbar-thumb{background:#3d434a;border:2px solid transparent;background-clip:padding-box;border-radius:8px}::-webkit-scrollbar-thumb:hover{background:#4f5760;background-clip:padding-box}
header{background:linear-gradient(180deg,rgba(48,53,58,.94),rgba(32,35,38,.9));border-bottom:1px solid rgba(255,255,255,.06);box-shadow:0 10px 28px rgba(0,0,0,.45)}
header h1{letter-spacing:-.02em}header h1 a{text-shadow:0 0 22px rgba(47,168,255,.25)}
.crumb{border-left-color:rgba(255,255,255,.1)}
.box,.dlg,.pfpanel,.taskpop,.pop,.fmenu-list{background:linear-gradient(180deg,#2e3338,#282c30);border:1px solid rgba(255,255,255,.055);box-shadow:var(--shadow)}
.flash{background:#2e3338;border-left:3px solid var(--accent);box-shadow:var(--shadow)}
.narrow .box{box-shadow:var(--shadow-lg),0 0 60px rgba(47,168,255,.1)}
input,select,textarea{background:#22262a;border:1px solid #373c42;border-radius:10px;color:var(--ink);box-shadow:inset 2px 2px 6px rgba(0,0,0,.5),inset -1px -1px 3px rgba(255,255,255,.03);transition:border-color .15s,box-shadow .18s}
input:hover,select:hover,textarea:hover{border-color:#474e57}
input:focus,select:focus,textarea:focus{outline:0;border-color:var(--accent);box-shadow:0 0 0 3px rgba(47,168,255,.16),0 0 16px rgba(47,168,255,.28)}
::placeholder{color:#6e7a87}
button:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
button{background:var(--blue);color:var(--accent-ink);border-radius:999px;padding:10px 20px;font-weight:600;box-shadow:0 8px 20px rgba(11,141,255,.3),inset 0 1px 0 rgba(255,255,255,.35);transition:transform .12s,box-shadow .2s,filter .2s}
button:hover{filter:brightness(1.06);box-shadow:0 10px 26px rgba(11,141,255,.42),0 0 18px rgba(0,212,255,.3),inset 0 1px 0 rgba(255,255,255,.35)}
button:active{transform:translateY(1px)}
button.ghost,.tab,.pfbtn,.taskbtn,.tl,.ib,.dlg-x,.taskpin,.tclose,.collapse-btn{background:linear-gradient(180deg,#373c42,#282c30);color:var(--ink);border:1px solid rgba(255,255,255,.07);box-shadow:var(--raise);border-radius:999px}
button.ghost{color:#ff9a9a;padding:5px 12px;font-size:13px;font-weight:500}
button.ghost:hover,.taskbtn:hover,.pfbtn:hover,.tl:hover{background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 14px rgba(47,168,255,.18)}
.tab{padding:7px 14px;font-size:14px}.tab.on{background:var(--blue);color:var(--accent-ink);border-color:transparent;box-shadow:0 6px 16px rgba(11,141,255,.4),0 0 16px rgba(0,212,255,.25)}
.ib{width:38px;height:38px;border-radius:50%;font-size:16px}.ib:hover{color:var(--accent);background:linear-gradient(180deg,#3d434a,#2c3035);box-shadow:var(--raise),0 0 14px rgba(47,168,255,.45)}
.burger{width:42px;height:42px;border-radius:50%;padding:0;align-items:center;justify-content:center;background:linear-gradient(180deg,#373c42,#282c30);border:1px solid rgba(255,255,255,.07);box-shadow:var(--raise)}
.burger:hover{background:linear-gradient(180deg,#3d434a,#2c3035)}
.burger span{background:#d3dbe4}
.badge{background:#3a4046;color:#cfd8e1;border-radius:999px;box-shadow:inset 1px 1px 3px rgba(0,0,0,.45)}
.badge.warn{background:linear-gradient(180deg,#ff8a8a,#e54848);color:#200606;box-shadow:0 0 12px rgba(255,122,122,.5)}
.badge.ok{background:var(--blue);color:var(--accent-ink);box-shadow:0 0 12px rgba(47,168,255,.45)}.badge.portfolio{background:var(--soon);color:var(--accent-ink);box-shadow:none;text-decoration:none}
.st{border-radius:999px;padding:3px 11px;font-weight:600;letter-spacing:.01em}
th{color:#93a1af;background:rgba(36,40,44,.92);letter-spacing:.06em}
th,td{border-bottom:1px solid rgba(255,255,255,.055)}
tbody tr[data-href]:hover{background:rgba(47,168,255,.07)}
.client-group td{background:rgba(255,255,255,.025)}
.alert{border-radius:12px;border:1px solid transparent}
.alert.late{background:var(--warn-bg);color:#ffb6b6;border-color:rgba(255,122,122,.28)}
.alert.soon{background:var(--soon-bg);color:#ffd995;border-color:rgba(255,194,75,.28)}
.prog i{height:8px;border-radius:999px;background:var(--blue);box-shadow:0 0 12px rgba(47,168,255,.7)}
.drop{border:2px dashed rgba(47,168,255,.28);border-radius:var(--radius);background:rgba(255,255,255,.015)}
.fsec.dragging .drop{border-color:var(--accent);box-shadow:inset 0 0 24px rgba(47,168,255,.18),0 0 18px rgba(47,168,255,.18)}
.moneycards>div,.bulkbar,.bulkbar2{background:#262a2e;border:1px solid rgba(255,255,255,.06);border-radius:12px}
.fitem:hover,.fitem.picked{background:rgba(47,168,255,.08)}.fitem.picked{border-color:rgba(47,168,255,.55)}
.fthumb{background:#262a2e;border-color:rgba(255,255,255,.07)}
.fico{background:#3a4046}.fico b{background:rgba(0,0,0,.6)}
.ini{background:var(--blue);color:var(--accent-ink);box-shadow:0 4px 14px rgba(11,141,255,.35)}
.ini.none{background:#3a4046;color:var(--mute);box-shadow:none}
.ph{border-color:rgba(255,255,255,.09);box-shadow:var(--raise)}
.drawer{background:linear-gradient(180deg,#2c3035,#212428);border-right:1px solid rgba(255,255,255,.06);box-shadow:14px 0 44px rgba(0,0,0,.6)}
.drawer a{border-radius:12px;margin:2px 10px;padding:11px 14px}
.drawer a:hover{background:rgba(255,255,255,.05)}
.drawer .d-link{border-radius:12px;margin:2px 10px;padding:11px 14px;width:calc(100% - 20px)}.drawer .d-link:hover{background:rgba(255,255,255,.05)}
.drawer a.cur{border-left:0;padding-left:14px;background:rgba(47,168,255,.14);color:#8fd6ff;box-shadow:inset 0 0 0 1px rgba(47,168,255,.28),0 0 18px rgba(47,168,255,.14)}
.d-sep{background:rgba(255,255,255,.07)}
.pfpanel,.taskpop,.pop,.fmenu-list{border-radius:16px;border:1px solid rgba(255,255,255,.07);background:linear-gradient(180deg,#30353a,#262a2e);box-shadow:var(--shadow-lg)}
.pfpanel a:hover,.fmenu-list button:hover,#cmdk-list a:hover{background:rgba(47,168,255,.12)}
.fmenu-list button{background:transparent;border:0;box-shadow:none;border-radius:8px;color:var(--ink)}
.fmenu-list button.danger{color:#ff9a9a}
.fmode button{border-radius:0;box-shadow:none;background:transparent}.fmode button.on{background:var(--blue);color:var(--accent-ink)}
.chk input[type=checkbox]{appearance:none;-webkit-appearance:none;position:relative;width:46px;min-width:0;height:25px;flex:none;border-radius:999px;background:#22262a;border:1px solid #373c42;box-shadow:inset 3px 3px 7px rgba(0,0,0,.55),inset -2px -2px 5px rgba(255,255,255,.04);cursor:pointer;transition:background .2s,box-shadow .2s}
.chk input[type=checkbox]::after{content:"";position:absolute;top:2px;left:2px;width:19px;height:19px;border-radius:50%;background:linear-gradient(180deg,#4d545c,#2f343a);box-shadow:1px 1px 4px rgba(0,0,0,.6);transition:transform .2s,background .2s}
.chk input[type=checkbox]:checked{background:rgba(47,168,255,.16);border-color:rgba(47,168,255,.55);box-shadow:inset 0 0 14px rgba(47,168,255,.35),0 0 14px rgba(47,168,255,.3)}
.chk input[type=checkbox]:checked::after{transform:translateX(21px);background:linear-gradient(180deg,#7ad4ff,#0b8dff);box-shadow:0 0 12px rgba(47,168,255,.85)}
input[type=checkbox],input[type=radio]{accent-color:var(--accent)}
.path{color:#93a1af}
.v-bar{background:rgba(20,23,26,.7);border-bottom:1px solid rgba(255,255,255,.07)}
.viewer{background:radial-gradient(900px 500px at 50% 0%,#22262a,#121518)}
/* календарь сроков */
.calhead{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:0 0 18px}
.calhead h2{margin:0 auto 0 0;font-size:20px;letter-spacing:-.02em}
.calnav{background:linear-gradient(180deg,#373c42,#282c30);border:1px solid rgba(255,255,255,.07);box-shadow:var(--raise);border-radius:999px;padding:8px 16px;font-size:14px;color:var(--ink)}
.calnav:hover{text-decoration:none;color:var(--accent);box-shadow:var(--raise),0 0 14px rgba(47,168,255,.35)}
.calmon{min-width:104px;text-align:center;font-size:17px;font-weight:600;color:#cfd8e1;letter-spacing:.02em}
.calwrap{background:linear-gradient(180deg,#2e3338,#282c30);border:1px solid rgba(255,255,255,.055);border-radius:var(--radius);box-shadow:var(--shadow);padding:14px;margin-bottom:16px}
.calwrap h2{margin:0 0 12px;font-size:16px}
table.cal{table-layout:fixed;border-collapse:separate;border-spacing:6px;width:100%;margin:0}
table.cal th{border:0;background:transparent;color:var(--mute);font-size:11px;letter-spacing:.12em;text-transform:uppercase;padding:0 6px 2px;text-align:left}
table.cal td{border:1px solid rgba(255,255,255,.055);border-radius:14px;background:#22262a;box-shadow:var(--in);padding:8px;vertical-align:top;height:96px;font-size:12px}
table.cal td.empty{background:transparent;border-color:transparent;box-shadow:none}
table.cal td b{display:block;margin-bottom:6px;font-size:12px;font-weight:600;color:#93a1af}
table.cal td.today{border-color:rgba(47,168,255,.5);box-shadow:var(--in),0 0 18px rgba(47,168,255,.16)}
table.cal td.today b{color:var(--accent)}
.ev{display:block;margin:0 0 4px;padding:4px 7px;border-radius:9px;background:rgba(47,168,255,.12);border:1px solid rgba(47,168,255,.3);color:#b6e2ff;font-size:11px;line-height:1.35;text-decoration:none;overflow:hidden;transition:background .15s,box-shadow .15s}
.ev:hover{text-decoration:none;background:rgba(47,168,255,.2);box-shadow:0 0 12px rgba(47,168,255,.35)}
.ev .evn{display:block;font-style:normal;font-size:10px;letter-spacing:.04em;color:#7fb8d8}
.ev span{display:block;margin-top:2px;font-size:10px;color:var(--mute)}
.ev.late{background:rgba(255,122,122,.12);border-color:rgba(255,122,122,.35);color:#ffb6b6}
.ev.late:hover{background:rgba(255,122,122,.2);box-shadow:0 0 12px rgba(255,122,122,.3)}
.ev.late .evn{color:#e08e8e}
.cal-load .loadrow{display:flex;flex-wrap:wrap;gap:8px}
.loadchip{display:inline-flex;align-items:center;gap:10px;background:linear-gradient(180deg,#373c42,#282c30);border:1px solid rgba(255,255,255,.07);border-radius:999px;padding:7px 14px;font-size:13px;box-shadow:var(--raise)}
.loadchip .badge{min-width:22px;text-align:center;font-style:normal}
@media(max-width:640px){table.cal th{font-size:9px;padding:0 3px}.calwrap{padding:8px;border-radius:14px}table.cal{border-spacing:3px}table.cal td{height:70px;padding:5px;border-radius:10px}.ev{font-size:10px;padding:3px 5px}.calmon{font-size:15px;min-width:84px}}
/* KPI, дашборд, календарь: дополнения */
.kpi{display:flex;gap:12px;flex-wrap:wrap;margin:0 0 16px}
.kpi>div{flex:1;min-width:150px;background:linear-gradient(180deg,#2e3338,#282c30);border:1px solid rgba(255,255,255,.055);border-radius:14px;box-shadow:var(--raise);padding:12px 14px}
.kpi>div span{display:block;color:var(--mute);font-size:12px}
.kpi>div b{font-size:20px}
.bars{display:flex;flex-direction:column;gap:4px}
.barrow{display:flex;align-items:center;gap:10px;font-size:12px}
.barrow>span{width:56px;flex:none;color:var(--mute);font-variant-numeric:tabular-nums}
.barrow>i{display:block;height:9px;min-width:2px;border-radius:999px;background:var(--blue);box-shadow:0 0 10px rgba(47,168,255,.55)}
.barrow>b{width:28px;text-align:right;color:#cfd8e1}
.calfilters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 12px}
.calfilters select{width:auto}.calfilters button{margin:0}.calfilters a{font-size:13px}
.caltoday{padding:8px 14px}
.calstats{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 12px;font-size:13px;color:var(--mute)}
.cal-d{display:flex;align-items:center;justify-content:space-between;gap:4px;margin-bottom:6px}
table.cal td b{margin:0}
table.cal td{max-height:96px;overflow:auto}
.cal-add{width:20px;height:20px;flex:none;display:inline-flex;align-items:center;justify-content:center;border-radius:50%;background:rgba(47,168,255,.12);border:1px solid rgba(47,168,255,.3);color:#8fd6ff;font-size:14px;line-height:1;text-decoration:none}
.cal-add:hover{text-decoration:none;background:rgba(47,168,255,.25);box-shadow:0 0 10px rgba(47,168,255,.4)}
.tk{display:block;margin:0 0 4px;padding:4px 7px;border-radius:9px;background:rgba(255,194,75,.1);border:1px solid rgba(255,194,75,.3);color:#ffd995;font-size:11px;line-height:1.35;text-decoration:none;overflow:hidden}
.tk:hover{text-decoration:none;background:rgba(255,194,75,.18)}
.tk .evn{display:block;font-style:normal;font-size:10px;color:#d7b075}
.tk.late{background:rgba(255,122,122,.1);border-color:rgba(255,122,122,.32);color:#ffb6b6}
@media(max-width:640px){.cal-d{margin-bottom:3px}.cal-add{width:17px;height:17px;font-size:12px}}
</style></head><body>
{% if user %}<header>
<button type="button" class="burger" id="burger" aria-label="Меню" aria-expanded="false" aria-controls="drawer"><span></span><span></span><span></span></button>
<script>window.UI_PREFS={{ ui_prefs|tojson }};function uiSave(k,v){try{localStorage.setItem('collapse:'+k,v)}catch(e){}try{var mt=document.querySelector('meta[name="csrf"]');fetch('/ui/prefs',{method:'POST',headers:{"Content-Type":"application/json","X-CSRF-Token":mt?mt.content:''},body:JSON.stringify({items:{[k]:v}})});}catch(e){}}</script>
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
  <a href="{{ url_for('today_page') }}" class="{{ 'cur' if request.endpoint == 'today_page' }}">Сегодня и просрочки</a>
  <a href="{{ url_for('board_page') }}" class="{{ 'cur' if request.endpoint == 'board_page' }}">Доска заказов</a>
  <a href="{{ url_for('calendar_page') }}" class="{{ 'cur' if request.endpoint == 'calendar_page' }}">Календарь</a>
  <a href="{{ url_for('tasks_page') }}" class="{{ 'cur' if request.endpoint == 'tasks_page' }}">Задачи{% if tasks_open %} <span class="badge warn">{{ tasks_open }}</span>{% endif %}</a>
  <a href="{{ url_for('notifications_page') }}" class="{{ 'cur' if request.endpoint == 'notifications_page' }}">Уведомления{% if notif_count %} <span class="badge warn">{{ notif_count }}</span>{% endif %}</a>
  <a href="{{ url_for('portfolio_page') }}" class="{{ 'cur' if request.endpoint == 'portfolio_page' }}">Портфолио{% if pf.missing %} <span class="badge warn">{{ pf.missing }}</span>{% endif %}</a>
  <a href="{{ url_for('archive_page') }}" class="{{ 'cur' if request.endpoint == 'archive_page' }}">Архив{% if pf.archived %} <span class="badge">{{ pf.archived }}</span>{% endif %}</a>
  {% if user.role in ('manager', 'owner') %}
  <a href="{{ url_for('clients') }}" class="{{ 'cur' if request.endpoint in ('clients', 'client') and not request.args.get('regular') }}">Клиенты</a>
  <a href="{{ url_for('clients', regular=1) }}" class="{{ 'cur' if request.endpoint == 'clients' and request.args.get('regular') }}">★ Постоянные клиенты</a>
  <div class="d-sep"></div>
  {% if has_perm('settings') %}<a href="{{ url_for('users') }}" class="{{ 'cur' if request.endpoint == 'users' }}">Сотрудники</a>
  <a href="{{ url_for('backups_page') }}" class="{{ 'cur' if request.endpoint == 'backups_page' }}">Снимки</a>{% endif %}
  <a href="{{ url_for('templates_page') }}" class="{{ 'cur' if request.endpoint == 'templates_page' }}">Шаблоны</a>
  {% if has_perm('money') %}<a href="{{ url_for('reports_page') }}" class="{{ 'cur' if request.endpoint == 'reports_page' }}">Отчёты</a>
  <a href="{{ url_for('documents_page') }}" class="{{ 'cur' if request.endpoint == 'documents_page' }}">Документы и долги</a>{% endif %}
  <a href="{{ url_for('workload_page') }}" class="{{ 'cur' if request.endpoint == 'workload_page' }}">Загрузка сотрудников</a>
  {% if has_perm('export') %}<a href="{{ url_for('import_page') }}" class="{{ 'cur' if request.endpoint == 'import_page' }}">Импорт и выгрузка</a>{% endif %}
  <a href="{{ url_for('services_page') }}" class="{{ 'cur' if request.endpoint == 'services_page' }}">Услуги и цены</a>
  <a href="{{ url_for('trash_page') }}" class="{{ 'cur' if request.endpoint == 'trash_page' }}">Корзина</a>
  <a href="{{ url_for('audit_page') }}" class="{{ 'cur' if request.endpoint == 'audit_page' }}">Журнал</a>
  {% if has_perm('settings') %}<a href="{{ url_for('security_page') }}" class="{{ 'cur' if request.endpoint == 'security_page' }}">Вход и 2FA</a>
  <a href="{{ url_for('diagnostics_page') }}" class="{{ 'cur' if request.endpoint == 'diagnostics_page' }}">Диагностика файлов</a>
  <a href="{{ url_for('settings_page') }}" class="{{ 'cur' if request.endpoint == 'settings_page' }}">Настройки</a>{% endif %}
  {% if user.role == 'owner' %}<a href="{{ url_for('owner_page') }}" class="{{ 'cur' if request.endpoint == 'owner_page' }}">Владелец: ключи</a>{% endif %}
  <a href="{{ url_for('agent_page') }}" class="{{ 'cur' if request.endpoint == 'agent_page' }}">ИИ-агент</a>
  {% if has_perm('settings') %}<a href="{{ url_for('update_page') }}" class="{{ 'cur' if request.endpoint == 'update_page' }}">Обновление</a>{% endif %}
  {% endif %}
  <div class="d-sep"></div>
  <a href="#" onclick="if(window.askNotify)window.askNotify();return false">🔔 Уведомления в браузере</a>
  <form method="post" action="{{ url_for('logout') }}"><button class="d-link" type="submit">Выйти</button></form>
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

{% macro cphoto(c, cls='ph sm') %}{% if c.photo %}<img class="{{ cls }}" src="{{ url_for('client_photo', cid=c.id) }}" alt="{{ c.name }}" onerror="this.hidden=true;this.nextElementSibling.hidden=false">{% endif %}<span class="{{ cls }} ini"{% if c.photo %} hidden{% endif %} aria-hidden="true">{{ (c.name or '?')[:1]|upper }}</span>{% endmacro %}
{% macro emptybox(text) %}<div class="empty">{{ text }}</div>{% endmacro %}
{% macro avatar(c) %}{% if c %}<span class="av-wrap" tabindex="0">
  {{ cphoto(c) }}
  <span class="pop"><b>{{ c.name }}</b>{% if c.regular %} <span class="st star">★ Постоянный</span>{% endif %}
  {% if user.role in ('manager', 'owner') %}{% if c.phone %}<br>📞 {{ c.phone }}{% endif %}{% if c.email %}<br>✉ {{ c.email }}{% endif %}{% if c.telegram %}<br>Telegram: {{ c.telegram }}{% endif %}{% if c.whatsapp %}<br>WhatsApp: {{ c.whatsapp }}{% endif %}{% if c.notes %}<br><i class="mute">{{ c.notes[:120] }}</i>{% endif %}{% endif %}</span></span>
{% else %}<span class="ph sm ini none" title="Клиент не указан">?</span>{% endif %}{% endmacro %}
{% if view in ('login', 'setup') %}
<form class="box narrow" method="post">
  <h2>{{ 'Вход' if view == 'login' else 'Первый запуск: создайте менеджера' }}</h2>
  {% if view == 'setup' %}<label>Имя</label><input name="full_name">{% endif %}
  <label>Логин</label><input name="username" value="{{ login_name or '' }}" required autofocus>
  <label>Пароль{{ ' (от 8 символов)' if view == 'setup' }}</label><input type="password" name="password" minlength="8" required>
  {% if need_totp %}<label>Код 2FA (6 цифр)</label><input name="code" inputmode="numeric" autocomplete="one-time-code" placeholder="000000" required>{% endif %}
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
<div class="grid one">
  <div class="box wrap"><h2>Сотрудники</h2>
    <table><tr><th>Имя</th><th>Логин</th><th>Роль</th><th>Права менеджера</th><th>Пароль и удаление</th></tr>
    {% for r in rows %}<tr><td><form class="inline" method="post" action="{{ url_for('user_name', uid=r.id) }}"><input name="name" value="{{ r.full_name }}" style="width:110px"><button>✓</button></form></td><td>{{ r.username }}</td><td>{{ ROLES[r.role] }}</td>
      <td>{% if r.role == 'manager' %}<form method="post" action="{{ url_for('user_perms', uid=r.id) }}" style="font-size:12px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">{% for k, label in PERM_LIST %}<label class="chk" title="{{ label }}" style="margin:0"><input type="checkbox" name="{{ k }}" {{ 'checked' if perm_checked(r, k) }}> {{ 'Деньги' if k == 'money' else ('Удаление' if k == 'delete' else ('Настройки' if k == 'settings' else 'Выгрузка')) }}</label>{% endfor %}<button style="padding:2px 6px;font-size:12px;margin:0">✓</button></form>{% else %}—{% endif %}</td>
      <td><form class="inline" method="post" action="{{ url_for('user_password', uid=r.id) }}"><input type="password" name="password" placeholder="от 8 символов" minlength="8" style="width:150px"><button>Сменить</button></form>
        {% if r.id != user.id %}<form method="post" action="{{ url_for('user_delete', uid=r.id) }}" onsubmit="return confirm('Удалить сотрудника?')" style="margin-top:6px"><button class="ghost">Удалить</button></form>{% endif %}</td></tr>{% endfor %}</table></div>
  <form class="box" method="post" action="{{ url_for('user_add') }}" style="max-width:420px"><h2>Новый сотрудник</h2>
    <label>Имя</label><input name="full_name"><label>Логин</label><input name="username" required>
    <label>Пароль</label><input type="password" name="password" minlength="8" required>
    <label>Роль</label><select name="role"><option value="executor">Исполнитель</option><option value="manager">Менеджер</option><option value="viewer">Наблюдатель (только чтение)</option></select>
    <button>Добавить</button></form>
</div>

{% elif view == 'import' %}
<div class="grid">
  <div class="box"><h2>Импорт из CSV</h2>
    <p class="mute">Файл с разделителем ; или , и первой строкой-заголовком. Кодировка UTF-8 или Windows-1251.</p>
    <form method="post" enctype="multipart/form-data" action="{{ url_for('import_page') }}">
      <label>Что импортировать</label>
      <select name="kind"><option value="clients">Клиенты</option><option value="orders">Заказы</option></select>
      <label>Файл CSV</label>
      <input type="file" name="file" accept=".csv,text/csv" required>
      <p class="mute">Колонки клиентов: имя, телефон, e-mail, telegram, whatsapp, заметки. Колонки заказов: заказ, клиент, описание, срок, сумма.</p>
      <button>Импортировать</button>
    </form></div>
  <div class="box"><h2>Выгрузка</h2>
    <p class="mute">Файлы XLSX открываются в Excel, LibreOffice и Google Таблицах.</p>
    <div class="tabs" style="flex-direction:column;margin:0">
      <a class="tab" href="/export/xlsx/orders">⬇ Заказы (XLSX)</a>
      <a class="tab" href="/export/xlsx/payments">⬇ Платежи (XLSX)</a>
      <a class="tab" href="/export/xlsx/clients">⬇ Клиенты (XLSX)</a>
                  <a class="tab" href="/export/xlsx/documents">⬇ Реестр документов (XLSX)</a>
      <a class="tab" href="{{ url_for('export_full') }}">⬇ Полный архив с файлами (ZIP)</a>
    </div>
    <p class="mute" style="margin-bottom:0">Полный архив — для переноса на другой компьютер. В нём база, ключ, настройки и все файлы заказов. На новом компьютере распакуйте архив и укажите папку <code>storage</code> при входе: «Папка хранилища» → «Открыть».</p></div>
</div>

{% elif view == 'settings' %}
<div class="grid">
  <a class="box" href="{{ url_for('settings_general_page') }}" style="text-decoration:none;color:inherit"><h2>Общие настройки</h2><p class="mute">Имя, папка хранилища, доступ по сети, брандмауэр.</p></a>
  <a class="box" href="{{ url_for('settings_notifications_page') }}" style="text-decoration:none;color:inherit"><h2>Уведомления</h2><p class="mute">Telegram, почта, оплата, стоимость часа, автоподстановка.</p></a>
  <a class="box" href="{{ url_for('settings_messages') }}" style="text-decoration:none;color:inherit"><h2>Шаблоны сообщений</h2><p class="mute">Готовые тексты клиенту: согласование, готово, напоминания.</p></a>
  <a class="box" href="{{ url_for('settings_docs_page') }}" style="text-decoration:none;color:inherit"><h2>Реквизиты</h2><p class="mute">Данные для КП, счетов и документов.</p></a>
  <a class="box" href="{{ url_for('settings_intake_page') }}" style="text-decoration:none;color:inherit"><h2>Приём заявок</h2><p class="mute">Вебхук, команды Telegram-бота.</p></a>
  {% if user.id == 1 %}<a class="box" href="{{ url_for('settings_license_page') }}" style="text-decoration:none;color:inherit"><h2>Подписка и лицензии</h2><p class="mute">Срок пробного периода, генерация ключей продления.</p></a>{% endif %}
  <form class="box" method="post" action="{{ url_for('ui_prefs_reset') }}"><h2>Вид разделов</h2><p class="mute">Свёрнутые и развёрнутые блоки запоминаются для вашего пользователя. Сброс вернёт их к обычному виду.</p><button>Сбросить вид</button></form>
</div>

{% elif view == 'settings_general' %}
{% if done %}<div class="box"><div class="alert soon">Настройки сохранены. Программа перезапустится через пару секунд.</div></div>{% else %}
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
<script>
const b=document.getElementById('browse');
function show(){if(window.pywebview&&window.pywebview.api)b.style.display='inline-block'}
window.addEventListener('pywebviewready',show);show();
b.onclick=async()=>{const r=await window.pywebview.api.pick_folder();if(r)document.getElementById('path').value=r};
</script>
{% endif %}

{% elif view == 'settings_notifications' %}
{% if done %}<div class="box"><div class="alert soon">Настройки сохранены. Программа перезапустится через пару секунд.</div></div>{% else %}
<div class="grid">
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
    <h2 style="margin-top:18px">Ответы клиентов с почты (IMAP)</h2>
    <p class="mute">Панель читает непрочитанные письма и добавляет их в историю заказа. Укажите тот же ящик, с которого отправляете письма.</p>
    <label>IMAP-сервер</label><input name="IMAP_HOST" value="{{ st.get('IMAP_HOST','') }}" placeholder="imap.yandex.ru">
    <div class="row"><div><label>Порт</label><input name="IMAP_PORT" value="{{ st.get('IMAP_PORT','993') }}"></div>
      <div><label>Логин</label><input name="IMAP_USER" value="{{ st.get('IMAP_USER','') }}"></div>
      <div><label>Папка</label><input name="IMAP_FOLDER" value="{{ st.get('IMAP_FOLDER','INBOX') }}"></div></div>
    <label>Пароль IMAP</label><input type="password" name="IMAP_PASS" value="" placeholder="{{ 'сохранён' if st.get('IMAP_PASS') else 'не задан' }}">
    <div class="row"><div><label>Проверять каждые, минут</label><input name="IMAP_INTERVAL" value="{{ st.get('IMAP_INTERVAL','10') }}"></div></div>
    <label class="chk"><input type="checkbox" name="IMAP_SSL" {{ 'checked' if st.get('IMAP_SSL','1') != '0' }}> Защищённое соединение (SSL)</label>
    <label class="chk"><input type="checkbox" name="clear_imap_pass"> Удалить сохранённый пароль IMAP</label>
    <label>Папка облачной копии снимков (полный путь)</label><input name="BACKUP_CLOUD_DIR" value="{{ st.get('BACKUP_CLOUD_DIR','') }}" placeholder="D:/Backup/Заказы">
    <label>Шаблон ссылки на оплату (необязательно)</label>
    <input name="PAY_LINK_TEMPLATE" value="{{ st.get('PAY_LINK_TEMPLATE','') }}" placeholder="https://pay.example.ru/?sum={sum}&order={order}">
    <p class="mute">Подстановки: {sum} — сумма, {order} — номер заказа, {no} — номер счёта, {title} — название. Если пусто, клиенту показывается страница «я оплатил» без кнопки провайдера.</p>
    <label class="chk"><input type="checkbox" name="WINDOWS_NOTIFY" {{ 'checked' if st.get('WINDOWS_NOTIFY', '1') != '0' }}> Всплывающие уведомления Windows на этом компьютере</label>
    <label class="chk"><input type="checkbox" name="WEEKLY_SUMMARY" {{ 'checked' if st.get('WEEKLY_SUMMARY', '1') != '0' }}> Еженедельная сводка по понедельникам (новые заказы, оплаты, долги, сроки)</label>
    <label class="chk"><input type="checkbox" name="AUTO_NOTIFY" {{ 'checked' if st.get('AUTO_NOTIFY') == '1' }}> Письмо клиенту при смене статуса</label>
    <label>На какие статусы отправлять</label><input name="AUTO_NOTIFY_STATUSES" value="{{ st.get('AUTO_NOTIFY_STATUSES','На проверке,Выполнен') }}">
    <label class="chk"><input type="checkbox" name="AUTO_REMIND_DEBT" {{ 'checked' if st.get('AUTO_REMIND_DEBT') == '1' }}> Напоминать клиенту о долге (не чаще раза в 7 дней)</label>
    <label>Стоимость часа работы, ₽ (для расчёта себестоимости и маржи)</label><input name="HOURLY_RATE" value="{{ st.get('HOURLY_RATE','') }}" placeholder="например, 800">
    <label>Сколько дней ждать ответа клиента</label><input name="REPLY_REMIND_DAYS" value="{{ st.get('REPLY_REMIND_DAYS','2') }}" inputmode="numeric" style="max-width:120px">
    <label class="chk"><input type="checkbox" name="clear_smtp_pass"> Удалить сохранённый пароль почты</label>
    <button>Сохранить уведомления</button></form>
  <form method="post" action="{{ url_for('settings_test_notify') }}" style="display:inline"><button class="ghost" style="color:var(--ink)">Отправить тестовое сообщение</button></form>
  <form method="post" action="{{ url_for('settings_imap_check') }}" style="display:inline"><button class="ghost" style="color:var(--ink)">Проверить почту сейчас</button></form>
  <form method="post" action="{{ url_for('settings_test_email') }}" class="row" style="align-items:end;margin-top:10px">
    <div style="flex:1"><label>Проверка почты: адрес</label><input name="to" value="{{ st.get('SMTP_TO','') }}" placeholder="you@example.ru"></div>
    <button style="margin:0;flex:none">Отправить тестовое письмо</button></form></div>
</div>
{% endif %}

{% elif view == 'settings_messages' %}
<div class="grid"><div class="box"><h2>Шаблоны сообщений клиенту</h2>
  <p class="mute">Эти тексты появляются в окне «Клиенту». Подстановки: {id} — номер заказа, {title} — название, {link} — ссылка для клиента, {hi} — имя клиента, {deadline} — срок, {debt} — долг.</p>
  <form method="post">
    {% for k, label in labels.items() %}<label>{{ label }}</label><textarea name="{{ k }}" rows="4">{{ saved.get(k) or defaults[k] }}</textarea>{% endfor %}
    <button>Сохранить шаблоны</button></form>
  <form method="post" style="margin-top:8px" onsubmit="return confirm('Вернуть стандартные тексты?')"><input type="hidden" name="reset" value="1"><button class="ghost" style="color:var(--ink)">Вернуть стандартные</button></form></div></div>

{% elif view == 'settings_docs' %}
{% if done %}<div class="box"><div class="alert soon">Настройки сохранены. Программа перезапустится через пару секунд.</div></div>{% else %}
<div class="grid">
<div class="box"><h2>Реквизиты для КП и счёта</h2>
  <p class="mute">Попадают в документ и PDF. Пустые поля не печатаются.</p>
  <form method="post" action="{{ url_for('settings_docs') }}">
    <label>Название / ФИО</label><input name="COMPANY_NAME" value="{{ st.get('COMPANY_NAME','') }}" placeholder="Студия «Пример» / Иванов И. И.">
    <div class="row"><div><label>ИНН</label><input name="COMPANY_INN" value="{{ st.get('COMPANY_INN','') }}"></div>
      <div><label>Телефон</label><input name="COMPANY_PHONE" value="{{ st.get('COMPANY_PHONE','') }}"></div></div>
    <label>Адрес</label><input name="COMPANY_ADDRESS" value="{{ st.get('COMPANY_ADDRESS','') }}">
    <label>E-mail</label><input name="COMPANY_EMAIL" value="{{ st.get('COMPANY_EMAIL','') }}">
    <label>Банковские реквизиты (для счёта)</label><textarea name="COMPANY_BANK" rows="2">{{ st.get('COMPANY_BANK','') }}</textarea>
    <label>Подпись в документе</label><input name="COMPANY_SIGN" value="{{ st.get('COMPANY_SIGN','') }}" placeholder="Исполнитель __________________">
    <label>Условия оплаты и сроки</label><textarea name="QUOTE_TERMS" rows="3">{{ st.get('QUOTE_TERMS','') }}</textarea>
    <label>Срок сессии, часов</label><input name="SESSION_HOURS" inputmode="numeric" value="{{ st.get('SESSION_HOURS','12') }}" style="max-width:120px">
    <button>Сохранить реквизиты</button></form></div>
</div>
{% endif %}

{% elif view == 'settings_intake' %}
{% if done %}<div class="box"><div class="alert soon">Настройки сохранены. Программа перезапустится через пару секунд.</div></div>{% else %}
<div class="grid">
<div class="box"><h2>Приём заявок</h2>
  <p class="mute">Публичная форма для клиентов: <a href="/brief">/brief</a> — заявка сразу становится заказом.</p>
  <label>Адрес вебхука (Telegram-бот или форма на сайте)</label>
  <input readonly value="{{ intake_url }}" onclick="this.select()" style="font-size:12px">
  <p class="mute" style="margin-bottom:0">POST JSON: <code>{"name":"...","contact":"...","title":"...","description":"..."}</code>. Принимает и обновления Telegram (message). Адрес содержит секрет — не публикуйте его.</p></div>
<div class="box"><h2>Команды Telegram-бота</h2>
  <p class="mute">Привяжите вебхук выше к боту. Команды работают только для chat_id из поля «Telegram: chat_id».</p>
  <p><code>/today</code> — сроки на сегодня и просроченные · <code>/tasks</code> — открытые задачи ·
     <code>/done 12</code> — выполнить задачу · <code>/status 5 В работе</code> — сменить статус заказа · <code>/help</code></p></div>
</div>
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
    <div><label>Размер, px (длинная сторона)</label><input type="number" min="800" max="4000" name="long_side" value="{{ ag.long_side }}"></div>
    <div><label>Лимит токенов в месяц</label><input type="number" min="0" name="limit_month" value="{{ ag.limit_month }}"></div></div>
  <p class="mute">Лимит 0 — без ограничения. Когда лимит исчерпан, новые сборки не запускаются.</p>
  <button>Сохранить</button></form>
<div><div class="box"><h2>Проверка</h2>
  <form method="post" action="{{ url_for('agent_test') }}"><button>Проверить подключение</button></form>
  <p class="mute">Выполнено сборок: {{ usage.runs }} · токенов: {{ usage.tin }} вх. / {{ usage.tout }} исх.<br>В этом месяце: {{ usage.month_runs }} сборок, {{ usage.month_tokens }} токенов{% if usage.limit %} из {{ usage.limit }}{% else %} (лимита нет){% endif %}.<br>Материалы заказа и образцы отправляются в Anthropic API для анализа.</p></div>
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
  {% if user.role in ('manager', 'owner') %}<a class="tab {{ 'on' if tab == 'soon' }}" href="{{ url_for('archive_page', tab='soon') }}">Скоро в архив<b>{{ soon|length }}</b></a>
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
    <td style="white-space:nowrap"><a href="{{ url_for('order', oid=o.id) }}">Открыть</a> <button class="ghost" style="margin-left:8px" formaction="{{ url_for('order_restore', oid=o.id) }}">Восстановить</button>{% if user.role in ('manager', 'owner') %} <button class="ghost" style="margin-left:8px" formaction="{{ url_for('order_pack', oid=o.id) }}" onclick="return confirm('Сжать все файлы заказа №{{ o.id }} в ZIP? Исходные файлы будут удалены.')" title="Сжать все файлы заказа в ZIP">🗜 Сжать файлы</button>{% endif %}</td></tr>{% endfor %}</table>
  <button name="action" value="restore">Восстановить выбранные</button>
  {% if user.role in ('manager', 'owner') %}<button name="action" value="pack" class="ghost" onclick="return confirm('Сжать все файлы выбранных заказов в ZIP? Исходные файлы будут удалены.')">🗜 Сжать файлы выбранных</button>{% endif %}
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
  <p class="mute">Перед каждым обновлением программы снимок создаётся автоматически.</p>
  {% if items %}<table><tr><th>Файл</th><th>Размер</th><th>Дата</th><th></th></tr>
  {% for it in items %}<tr><td>{{ it.name }}</td><td>{{ it.size }}</td><td>{{ it.mtime }}</td>
    <td><form method="post" action="{{ url_for('backups_restore') }}" style="display:inline"><input type="hidden" name="name" value="{{ it.name }}"><button class="ghost">Восстановить</button></form></td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Снимков пока нет.</div>{% endif %}
</div>

{% elif view == 'audit' %}
<div class="box wrap">
  <h2 style="margin:0 0 8px">Журнал изменений</h2>
  <form method="get" class="filters" style="margin-bottom:10px">
    <select name="entity" aria-label="Объект"><option value="">Все объекты</option>{% for k, v in (('order','Заказ'),('file','Файл'),('client','Клиент'),('user','Сотрудник')) %}<option value="{{ k }}" {{ 'selected' if entity == k }}>{{ v }}</option>{% endfor %}</select>
    <input name="eid" value="{{ eid }}" inputmode="numeric" placeholder="ID объекта" style="max-width:130px" aria-label="ID объекта">
    <input name="action" value="{{ action }}" placeholder="Действие (например, edit)" style="max-width:210px" aria-label="Действие">
    <button>Показать</button>
    {% if entity or eid or action %}<a href="{{ url_for('audit_page') }}">Сбросить</a>{% endif %}
  </form>
  {% if rows %}<table><tr><th>Время</th><th>Пользователь</th><th>Действие</th><th>Объект</th><th>ID</th><th>Было</th><th>Стало</th><th>Примечание</th></tr>
  {% for r in rows %}<tr><td class="mute" style="white-space:nowrap">{{ r['at']|dt }}</td><td>{{ r['username'] or '—' }}</td><td>{{ r['action'] }}</td><td>{{ r['entity'] }}</td><td>{% if r['entity'] == 'order' and r['entity_id'] %}<a href="{{ url_for('order', oid=r['entity_id']) }}">{{ r['entity_id'] }}</a>{% else %}{{ r['entity_id'] or '—' }}{% endif %}</td><td class="mute">{{ r['old_value'] or '' }}</td><td class="mute">{{ r['new_value'] or '' }}</td><td class="mute">{{ r['note'] or '' }}</td></tr>{% endfor %}</table>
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
  {% if rows %}<table><tr><th>Имя</th><th>Заказ</th><th>Клиент</th><th>Срок (дн.)</th><th>Состав</th><th></th></tr>
  {% for t in rows %}<tr><td>{{ t.name }}</td><td><b>{{ t.title }}</b>{% if t.description %}<br><span class="mute" style="font-size:12px">{{ t.description[:120] }}</span>{% endif %}</td><td>{{ t.client_name or '—' }}</td><td>{{ t.deadline_days }}</td>
    <td class="mute">{{ t.n_tasks }} задач · {{ t.n_items }} позиций КП</td>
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
  <form class="box" method="post" action="{{ url_for('update_auto') }}"><h2>Автообновление</h2>
    <p class="mute">Подходит установленной копии. Ночью (2–5 часов) программа сама поставит новую версию и перезапустится. Перед этим она делает снимок базы. Если новая версия не запустится, сторож вернёт прошлую.</p>
    <label class="chk"><input type="checkbox" name="auto" value="1" {{ 'checked' if auto }}> Ставить обновления сам</label>
    <button>Сохранить</button></form>
  <form class="box" method="post" action="{{ url_for('update_upload') }}" enctype="multipart/form-data" onsubmit="return confirm('Установить обновление из файла и перезапустить программу?')">
    <h2>Обновить из файла</h2><p class="mute">Выберите файл {{ 'OrdersPanel.exe' if mode == 'exe' else 'app.py' }} новой версии и файл version.json из той же папки обновления: по нему проверяются контрольная сумма и версия. Ставьте обновления только из надёжных источников. Копия текущей версии сохранится в папке backup.</p>
    <label>Файл новой версии — {{ 'OrdersPanel.exe' if mode == 'exe' else 'app.py' }}</label>
    <input type="file" name="file" accept="{{ '.exe' if mode == 'exe' else '.py' }}" required>
    <label>Файл version.json (из той же папки)</label>
    <input type="file" name="meta" accept=".json,application/json" required><button>Установить</button></form>
  <div class="box"><h2>Перенос на другой компьютер</h2>
    <p class="mute">Пакет: программа, пустой config.txt и инструкция. Заказы и файлы копируются отдельно из папки данных.</p>
    <form method="get" action="{{ url_for('portable_zip') }}"><button>⬇ Скачать пакет</button></form></div></div>

{% elif view == 'clients' %}
<div class="tabs"><a class="tab {{ 'on' if not reg and not sleep }}" href="{{ url_for('clients') }}">Все клиенты</a><a class="tab {{ 'on' if reg }}" href="{{ url_for('clients', regular=1) }}">★ Постоянные клиенты</a><a class="tab {{ 'on' if sleep }}" href="{{ url_for('clients', sleep=60) }}">😴 Спящие (60+ дн.)</a></div>
<div class="grid">
  <div class="box wrap">
    <form method="get" class="row" style="margin-bottom:10px"><input name="q" value="{{ q }}" placeholder="Поиск по имени, телефону, e-mail"><select name="sleep" aria-label="Спящие клиенты"><option value="">Все клиенты</option>{% for d in (30, 60, 90, 180) %}<option value="{{ d }}" {{ 'selected' if sleep == d }}>Спящие {{ d }}+ дн.</option>{% endfor %}</select>{% if reg %}<input type="hidden" name="regular" value="1">{% endif %}<button style="flex:none">Найти</button></form>
    {% if rows %}<table><tr><th></th><th>Клиент</th><th>Контакты</th><th>Заказов</th><th>Последний заказ</th></tr>
    {% for r in rows %}<tr><td>{{ cphoto(r) }}</td>
      <td><a href="{{ url_for('client', cid=r.id) }}"><b>{{ r.name }}</b></a>{% if r.regular %} <span class="st star">★</span>{% endif %}</td>
      <td class="mute">{{ r.phone or '' }}<br>{{ r.email or '' }}{% if r.telegram %}<br>TG: {{ r.telegram }}{% endif %}{% if r.whatsapp %}<br>WA: {{ r.whatsapp }}{% endif %}</td><td>{{ r.n }}</td>
      <td class="mute">{{ r.last_date|ru_date if r.last_date else '—' }}{% if r.idle_days is not none %} · {{ r.idle_days }} дн.{% endif %}</td></tr>{% endfor %}</table>
    {% if pages > 1 %}<div class="pager"><a class="tab {{ 'off' if page <= 1 }}" href="{{ url_for('clients', regular=1 if reg else None, sleep=sleep or None, q=q or None, page=page - 1) if page > 1 else '#' }}">←</a><span class="mute">Страница {{ page }} из {{ pages }}</span><a class="tab {{ 'off' if page >= pages }}" href="{{ url_for('clients', regular=1 if reg else None, sleep=sleep or None, q=q or None, page=page + 1) if page < pages else '#' }}">→</a><span class="mute">по {{ per }} на странице</span></div>{% endif %}
    {% else %}{{ emptybox('Спящих клиентов нет — все недавно заказывали.' if sleep else ('Постоянных клиентов пока нет. Отметьте клиента в его карточке.' if reg else 'Клиентов пока нет.')) }}{% endif %}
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
<div class="kpi" style="margin-bottom:16px">
  <div><span>Заказов</span><b>{{ stats.count }}</b></div>
  <div><span>Сумма</span><b>{{ stats.amount|money }}</b></div>
  <div><span>Оплачено</span><b>{{ stats.paid|money }}</b></div>
  <div><span>Долг</span><b style="color:{{ 'var(--warn)' if stats.debt > 0 else 'inherit' }}">{{ stats.debt|money }}</b></div>
  <div><span>Средний чек</span><b>{{ stats.avg|money }}</b></div>
  <div><span>Последний заказ</span><b style="font-size:13px">{{ stats.last or '—' }}</b></div>
  <div><span>LTV (оплачено)</span><b>{{ ltv|money }}</b></div>
  <div><span>Клиент</span><b style="font-size:13px">{{ 'повторный' if repeat else 'первый заказ' }}</b></div>
</div>
<div class="grid">
  <div class="box wrap"><h2>Заказы клиента</h2>
    {% if orders %}<table><tr><th>№</th><th>Заказ</th><th>Срок</th><th>Статус</th></tr>
    {% for o in orders %}<tr><td>{{ o.id }}</td><td><a href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a>{% if o.archived %} <span class="st">📦 архив</span>{% endif %}</td><td>{{ o.deadline|ru_date }}</td><td><span class="st st-{{ o.status }}">{{ o.status }}</span></td></tr>{% endfor %}</table>
    {% else %}{{ emptybox('Заказов пока нет.') }}{% endif %}</div>
  <div>
    <form class="box" method="post" action="{{ url_for('client_edit', cid=c.id) }}" enctype="multipart/form-data"><h2>Клиент №{{ c.id }}</h2>
      {{ cphoto(c, 'ph') }}{% if c.photo %}<label class="chk"><input type="checkbox" name="remove_photo"> Удалить фото</label>{% endif %}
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
    {% if merge_targets %}<form method="post" action="{{ url_for('client_merge', cid=c.id) }}" onsubmit="return confirm('Объединить клиентов? Эта карточка будет удалена, заказы и письма перейдут к выбранному клиенту.')">
      <h2>Объединить дубль</h2>
      <label>Перенести всё к клиенту</label>
      <select name="target" required><option value="">— выберите клиента —</option>{% for t in merge_targets %}<option value="{{ t.id }}">{{ t.name }}{% if t.phone %} · {{ t.phone }}{% endif %}</option>{% endfor %}</select>
      <button class="ghost" style="margin-top:8px">Объединить</button>
      <p class="mute">Заказы, письма, шаблоны и контакты перейдут к выбранному клиенту. Эта карточка удалится.</p></form>{% endif %}
  </div>
</div>
<div class="box" style="margin-top:16px"><h2>История клиента</h2>
  <form method="get" action="{{ url_for('reconcile_pdf', cid=c.id) }}" class="row" style="align-items:end;margin-bottom:10px">
    <div><label>Акт сверки с</label><input type="date" name="from" value="{{ rec_from }}"></div>
    <button style="margin:0;flex:none">Скачать акт сверки (PDF)</button></form>
  {% if timeline %}<table><tr><th>Когда</th><th>Событие</th></tr>
  {% for at, text, url in timeline %}<tr><td class="mute" style="white-space:nowrap">{{ at[:16] }}</td><td>{% if url %}<a href="{{ url }}">{{ text }}</a>{% else %}{{ text }}{% endif %}</td></tr>{% endfor %}
  </table>{% else %}{{ emptybox('Событий пока нет.') }}{% endif %}</div>

{% elif view == 'index' %}
{% if remote_upd %}<div class="alert soon" style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;border-left:4px solid var(--soon)">⬆ <span>Доступно обновление программы: версия <b>{{ remote_upd.version }}</b>{% if remote_upd.notes %} — {{ remote_upd.notes }}{% endif %}</span><a href="{{ url_for('update_page') }}" style="font-weight:600;white-space:nowrap">Обновить →</a></div>{% endif %}
{% if upd and not (remote_upd and remote_upd.version == upd.version) %}<div class="alert soon">Найдено обновление программы: версия <b>{{ upd.version }}</b>. <a href="{{ url_for('update_page') }}">Установить</a></div>{% endif %}
{% if arch and arch.n %}<div class="alert soon">Скоро в архив: заказов — <b>{{ arch.n }}</b>. <a href="{{ url_for('archive_page', tab='soon') }}">Посмотреть</a></div>{% endif %}
{% if alerts %}<details class="alerts">
  <summary>Сроки: <b>{{ alerts|length }}</b>{% if late_n %} · <span class="late-t">просрочено {{ late_n }}</span>{% endif %}{% if alerts|length > late_n %} · скоро {{ alerts|length - late_n }}{% endif %}</summary>
  {% for o, d in alerts %}<div class="alert {{ d[0] }}"><a href="{{ url_for('order', oid=o.id) }}">№{{ o.id }} {{ o.title }}</a> — {{ d[1] }}</div>{% endfor %}
</details>{% endif %}
<div class="tabs">
  <a class="tab {{ 'on' if not status }}" href="{{ index_url(status='') }}">Все<b>{{ total }}</b></a>
  {% for s in statuses %}<a class="tab {{ 'on' if status == s }}" href="{{ index_url(status=s) }}">{{ s }}<b>{{ counts.get(s, 0) }}</b></a>{% endfor %}
  {% if user.role in ('manager', 'owner') %}<button type="button" class="newbtn" onclick="document.getElementById('newdlg').showModal()">+ Новый заказ</button>{% endif %}
</div>
<div class="grid one">
  <div class="box ovbox">
    <form method="get" class="filters">
      {% if status %}<input type="hidden" name="status" value="{{ status }}">{% endif %}
      <input type="search" name="q" value="{{ q }}" placeholder="Поиск: №, название, описание, клиент, телефон">
      {% if user.role in ('manager', 'owner') %}<select name="exec" aria-label="Исполнитель"><option value="">Все исполнители</option>
        <option value="none" {{ 'selected' if ex == 'none' }}>Без исполнителя</option>
        {% for e in execs %}<option value="{{ e.id }}" {{ 'selected' if ex == e.id|string }}>{{ e.full_name }}</option>{% endfor %}</select>
      <select name="due" aria-label="Срок"><option value="">Любой срок</option>
        <option value="late" {{ 'selected' if due == 'late' }}>Просроченные</option>
        <option value="soon" {{ 'selected' if due == 'soon' }}>Срок ≤ {{ SOON_DAYS }} дн.</option>
        <option value="week" {{ 'selected' if due == 'week' }}>Срок до 7 дней</option>
        <option value="none" {{ 'selected' if due == 'none' }}>Без срока</option></select>{% endif %}
      {% if user.role in ('manager', 'owner') %}<select name="client" aria-label="Клиент"><option value="">Все клиенты</option>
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
    <div class="savedf">
      {% for f in filters %}<span class="chip"><a href="{{ url_for('index') }}?{{ f.query }}" title="{{ f.query }}">{{ f.name }}</a><form method="post" action="{{ url_for('filter_delete', fid=f.id) }}"><button class="x" title="Удалить фильтр">✕</button></form></span>{% endfor %}
      {% if q or ex or due or client or hasf or status %}<form method="post" action="{{ url_for('filter_save') }}" class="savef"><input type="hidden" name="query" value="{{ saved_query }}"><input name="name" placeholder="Название фильтра" required><button class="ghost" style="color:var(--ink)">★ Сохранить фильтр</button></form>{% endif %}
    </div>
    {% if q or ex or due or client or hasf %}<p class="mute">Найдено: {{ orders|length }} из {{ total }}</p>{% endif %}
    {% if orders and user.role in ('manager', 'owner') %}<form id="bulkorders" method="post" action="{{ url_for('orders_bulk') }}" class="bulkbar2">
      <b>Выбранные:</b>
      <select name="status" aria-label="Новый статус"><option value="">Статус…</option>{% for s in statuses %}<option>{{ s }}</option>{% endfor %}</select>
      <button name="action" value="status">Применить статус</button>
      <select name="assignee" aria-label="Исполнитель"><option value="">Исполнитель…</option>{% for e in execs %}<option value="{{ e.id }}">{{ e.full_name }}</option>{% endfor %}</select>
      <button name="action" value="assign">Назначить</button>
      <input type="date" name="new_deadline" aria-label="Новый срок заказа">
      <button name="action" value="deadline">Указать срок</button>
      <button name="action" value="archive" class="ghost" style="color:var(--warn)" onclick="return confirm('Отправить выбранные заказы в архив?')">В архив</button>
    </form>{% endif %}
    {% if orders %}<table><tr>{% if user.role in ('manager', 'owner') %}<th><input type="checkbox" aria-label="Выбрать все" onclick="document.querySelectorAll('.osel').forEach(function(c){c.checked=this.checked},this)"></th>{% endif %}<th>№</th><th>Заказ</th><th>Исполнитель</th><th>Срок</th><th>Статус</th><th>Файлы<br><span class="mute">мат./гот./исх.</span></th><th>Задачи</th><th>Портфолио</th></tr>
    {% set ns = namespace(prev=None) %}
    {% for o in orders %}{% set _cname = (cmap.get(o.client_id).name if cmap.get(o.client_id) else (o.client or 'Клиент не указан')) %}{% if group and _cname != ns.prev %}<tr class="client-group"><td colspan="9"><b>{{ _cname }}</b> <span class="mute">· {{ client_counts.get(_cname.lower(), 0) }} заказ(ов)</span></td></tr>{% set ns.prev = _cname %}{% endif %}{% set d = due_info(o) %}<tr data-href="{{ url_for('order', oid=o.id) }}">
      {% if user.role in ('manager', 'owner') %}<td><input type="checkbox" class="osel" form="bulkorders" name="ids" value="{{ o.id }}" aria-label="Выбрать заказ №{{ o.id }}" onclick="event.stopPropagation()"></td>{% endif %}
      <td>{{ o.id }}</td>
      <td><div class="who">{{ avatar(cmap.get(o.client_id)) }}<div><a href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a><br><span class="mute">{{ '★ ' if regs.get(o.client_id) }}{% if cmap.get(o.client_id) and not o.archived %}<a href="{{ url_for('client', cid=o.client_id) }}" title="Карточка клиента">{{ o.client }}</a>{% if cmap[o.client_id].phone %} · {{ cmap[o.client_id].phone }}{% endif %}{% else %}{{ o.client or 'Клиент не указан' }}{% endif %}</span></div></div></td>
      <td>{{ names.get(o.assignee_id) or '—' }}</td>
      <td>{{ o.deadline|ru_date }}{% if d %}<span class="due {{ d[0] }}">{{ d[1] }}</span>{% endif %}</td>
      <td><span class="st st-{{ o.status }}">{{ o.status }}</span>
        {% if user.role != 'viewer' and (user.role in ('manager', 'owner') or o.status != 'Выполнен') %}<form class="stform" method="post" action="{{ url_for('set_status', oid=o.id) }}">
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
      <td>{% if port %}<a class="pfc ok" href="{{ url_for('order', oid=o.id) }}#portfolio" title="Портфолио заказа">✔ {{ port }}</a>{% elif o.status == 'Выполнен' %}<a class="pfc no" href="{{ url_for('order', oid=o.id) }}#portfolio" title="Заказ выполнен, портфолио не загружено">✖ нет</a>{% else %}<a class="mute" href="{{ url_for('order', oid=o.id) }}#portfolio" title="Портфолио не загружено">—</a>{% endif %}</td></tr>    {% endfor %}</table>
    {% if pages > 1 %}<div class="pager"><a class="tab {{ 'off' if page <= 1 }}" href="{{ purl(page - 1) if page > 1 else '#' }}">←</a><span class="mute">Страница {{ page }} из {{ pages }}</span><a class="tab {{ 'off' if page >= pages }}" href="{{ purl(page + 1) if page < pages else '#' }}">→</a><span class="mute">по {{ per }} на странице</span></div>{% endif %}
    {% else %}{{ emptybox('Заказов нет. Создайте первый кнопкой «+ Новый заказ».' if user.role in ('manager', 'owner') else 'Вам пока не назначены заказы.') }}{% endif %}
  </div>
</div>
{% if user.role in ('manager', 'owner') %}
<dialog id="newdlg" class="dlg">
  <form method="post" action="{{ url_for('new') }}" enctype="multipart/form-data">
    <div class="dlg-h"><h2>Новый заказ</h2><button type="button" class="dlg-x" onclick="this.closest('dialog').close()" aria-label="Закрыть">✕</button></div>
    <label>Название</label><input name="title" required value="{{ draft.get('title','') }}"><label>Клиент</label><select name="client_id" id="clientSel"><option value="">— не выбран / новый —</option>{% for c in cls %}{% set lo = last_orders.get(c.id) %}<option value="{{ c.id }}" {{ 'selected' if draft.get('client_id')|string == c.id|string }} data-href="{{ url_for('client', cid=c.id) }}" data-phone="{{ c.phone or '' }}" data-regular="{{ 1 if c.regular else 0 }}" data-title="{{ (lo['title'] if lo else '')|e }}" data-desc="{{ (lo['description'] if lo else '')|e }}" data-deadline="{{ (lo['deadline'] if lo else '')|e }}" data-assignee="{{ (lo['assignee_id'] if lo else '')|e }}" data-source="{{ (lo['source'] if lo else '')|e }}">{{ '★ ' if c.regular }}{{ c.name }}</option>{% endfor %}</select>
    <div id="clientInfo" class="client-info">
      <div id="clientInfoText"></div>
      <a id="clientLink" href="#" target="_blank">Открыть карточку клиента →</a>
    </div>
    <div id="newClientBlock">
    <label>Или новый клиент</label><input name="new_client" placeholder="Имя / компания" value="{{ draft.get('new_client','') }}"><input name="new_phone" placeholder="Телефон" style="margin-top:6px" value="{{ draft.get('new_phone','') }}">
    <label>Фото нового клиента</label><input type="file" name="new_photo" accept="image/*">
    <label class="chk"><input type="checkbox" name="new_regular" {{ 'checked' if draft.get('new_regular') }}> Постоянный клиент</label>
    </div>
    <label>Исполнитель</label><select name="assignee"><option value="">Не назначен</option>{% for e in execs %}<option value="{{ e.id }}" {{ 'selected' if draft.get('assignee')|string == e.id|string }}>{{ e.full_name }}</option>{% endfor %}</select>
    <label>Источник заказа</label><select name="source"><option value="">Не указан</option>{% for s in ORDER_SOURCES %}<option {{ 'selected' if draft.get('source') == s }}>{{ s }}</option>{% endfor %}</select>
    <label>Срок сдачи</label><input type="date" name="deadline" value="{{ draft.get('deadline') or new_deadline or '' }}">
    <label>Описание и требования</label><textarea name="description" rows="4">{{ draft.get('description','') }}</textarea>
    <label>Прикрепить файлы (ТЗ, образцы)</label><input type="file" name="files" multiple><input type="file" name="files" accept="image/*" capture="environment" aria-label="Снять фото на телефон" style="margin-top:6px">
    <button>Создать заказ</button></form>
<script>
(function(){
  var sel=document.getElementById('clientSel');
  var info=document.getElementById('clientInfo');
  var txt=document.getElementById('clientInfoText');
  var link=document.getElementById('clientLink');
  var blk=document.getElementById('newClientBlock');
  if(!sel) return;
  var form=sel.closest('form');
  function fillIfEmpty(name, val){
    var el=form && form.querySelector('[name="'+name+'"]');
    if(el && !el.value && val) el.value=val;
  }
  function upd(){
    var o=sel.options[sel.selectedIndex];
    if(sel.value){
      var phone=o.getAttribute('data-phone')||'';
      var reg=o.getAttribute('data-regular')==='1';
      txt.textContent=[phone?'Телефон: '+phone:'', reg?'постоянный':''].filter(Boolean).join(' · ');
      link.href=o.getAttribute('data-href')||'#';
      info.style.display=(phone||reg)?'block':'none';
      blk.style.display='none';
      fillIfEmpty('title', o.getAttribute('data-title'));
      fillIfEmpty('description', o.getAttribute('data-desc'));
      fillIfEmpty('deadline', o.getAttribute('data-deadline'));
      fillIfEmpty('assignee', o.getAttribute('data-assignee'));
      fillIfEmpty('source', o.getAttribute('data-source'));
    } else {
      info.style.display='none';
      blk.style.display='block';
    }
  }
  sel.addEventListener('change',upd);
  upd();
})();
</script>
</dialog>
{% if new_open %}<script>document.getElementById('newdlg').showModal()</script>{% endif %}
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
    {% if user.role in ('manager', 'owner') %}<select name="assignee" aria-label="Исполнитель"><option value="">Все исполнители</option>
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
    <td>{{ t.due|ru_date }}</td>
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
      {% if user.role in ('manager', 'owner') or t.created_by == user.id or t.assignee_id == user.id %}
      <button type="button" class="ib" onclick="document.getElementById('edittask{{ t.id }}').showModal()" title="Редактировать">✎</button>
      {% endif %}
      {% if user.role in ('manager', 'owner') or t.created_by == user.id %}
      <form method="post" action="{{ url_for('task_delete', tid=t.id) }}" style="display:inline" onsubmit="return confirm('Удалить задачу?')"><input type="hidden" name="next" value="{{ request.full_path.rstrip('?') }}"><button class="ib ghost" title="Удалить">✕</button></form>
      {% endif %}
    </td>
  </tr>
  {% if user.role in ('manager', 'owner') or t.created_by == user.id or t.assignee_id == user.id %}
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

{% elif view == 'calendar' %}
{{ cal_html|safe }}
{% elif view == 'dashboard' %}
{{ dash_html|safe }}
{% elif view == 'reports' %}
{{ rep_html|safe }}
{% elif view == 'documents' %}
{{ docs_html|safe }}
{% elif view == 'workload' %}
{{ wl_html|safe }}
{% elif view == 'trash' %}
{{ trash_html|safe }}
{% elif view == 'services' %}
{{ services_html|safe }}
{% elif view == 'quote' %}
{{ quote_html|safe }}
{% elif view == 'today' %}
<div class="tabs"><a class="tab on" href="{{ url_for('today_page') }}">Сроки</a><a class="tab" href="{{ url_for('board_page') }}">Доска</a><a class="tab" href="{{ url_for('calendar_page') }}">Календарь</a></div>
{% set over = orders|selectattr('deadline','lt',today)|list %}
{% set tday = orders|selectattr('deadline','eq',today)|list %}
{% set week = orders|rejectattr('deadline','lt',today)|rejectattr('deadline','gt',soon)|list %}
<div class="kpi" style="margin-bottom:16px">
  <div><span>Просрочено заказов</span><b style="color:var(--warn)">{{ over|length }}</b></div>
  <div><span>Сдать сегодня</span><b>{{ tday|length }}</b></div>
  <div><span>На неделе</span><b>{{ week|length }}</b></div>
  <div><span>Задач в работе</span><b>{{ tasks|selectattr('due','lt',today)|list|length + tasks|selectattr('due','eq',today)|list|length }}</b></div>
  <div><span>Ждут ответа</span><b style="color:{{ 'var(--warn)' if awaiting else 'inherit' }}">{{ awaiting|length }}</b></div>
</div>
<div class="box"><h2>Заказы по срокам</h2>
{% if orders %}<table><tr><th>№</th><th>Заказ</th><th>Клиент</th><th>Срок</th><th>Исполнитель</th><th>Статус</th><th></th></tr>
{% for o in orders %}{% if o.deadline <= soon %}<tr>
  <td>{{ o.id }}</td><td><a href="{{ url_for('order', oid=o.id) }}"><b>{{ o.title }}</b></a></td>
  <td class="mute">{{ o.client or '—' }}</td>
  <td class="{{ 'due late' if o.deadline < today else ('due soon' if o.deadline == today else '') }}">{{ o.deadline|ru_date }}</td>
  <td class="mute">{{ names.get(o.assignee_id) or '—' }}</td>
  <td><span class="st st-{{ o.status }}">{{ o.status }}</span></td>
  <td>{% if user.role != 'viewer' %}<form method="post" action="{{ url_for('set_status', oid=o.id) }}" style="margin:0"><input type="hidden" name="next" value="{{ url_for('today_page') }}">
    <select name="status" onchange="this.form.submit()" style="width:auto;padding:2px 5px;font-size:12px">{% for s in (statuses if user.role in ('manager', 'owner') else ['В работе','На проверке']) %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}</select></form>{% endif %}</td></tr>{% endif %}{% endfor %}</table>
{% else %}<div class="empty">На ближайшую неделю сроков нет. Так держать.</div>{% endif %}</div>
<div class="box"><h2>Задачи по срокам</h2>
{% if tasks %}<table><tr><th>Задача</th><th>Заказ</th><th>Исполнитель</th><th>Срок</th><th>Статус</th></tr>
{% for t in tasks %}{% if t.due <= soon %}<tr>
  <td>{{ t.title }}</td><td><a href="{{ url_for('order', oid=t.order_id) }}#sec-tasks">№{{ t.order_id }} {{ t.otitle }}</a></td>
  <td class="mute">{{ t.aname or '—' }}</td>
  <td class="{{ 'due late' if t.due < today else ('due soon' if t.due == today else '') }}">{{ t.due|ru_date }}</td>
  <td><span class="st">{{ t.status }}</span></td></tr>{% endif %}{% endfor %}</table>
{% else %}<div class="empty">Открытых задач с датой нет.</div>{% endif %}</div>
<div class="box"><h2>Клиенты без ответа</h2>
<p class="mute">Вы отправили сообщение, а ответа нет больше {{ reply_days }} дн.</p>
{% if awaiting %}<table><tr><th>№</th><th>Заказ</th><th>Клиент</th><th>Отправлено</th><th>Писем</th></tr>
{% for o in awaiting %}<tr><td>{{ o.id }}</td><td><a href="{{ url_for('order', oid=o.id) }}#msg"><b>{{ o.title }}</b></a></td>
  <td class="mute">{{ o.client or '—' }}</td><td class="mute">{{ o.last_at[:16] }}</td><td>{{ o.n }}</td></tr>{% endfor %}</table>
{% else %}<div class="empty">Все ответили или сообщений не было.</div>{% endif %}</div>
{% elif view == 'board' %}
<p class="mute" style="margin-top:0">Перетащите карточку в другой столбец — статус заказа изменится.</p>
<div class="board">
{% for s in statuses %}<div class="bcol" data-status="{{ s }}">
  <h3>{{ s }} <span class="mute">{{ cols[s]|length }}</span></h3>
  {% for o in cols[s] %}<a class="bcard" href="{{ url_for('order', oid=o.id) }}" draggable="true" data-id="{{ o.id }}">
    <b>№{{ o.id }} {{ o.title }}</b>
    <span class="mute">{{ cmap.get(o.client_id).name if cmap.get(o.client_id) else (o.client or '—') }}</span>
    <span class="bmeta"><span class="{{ 'due late' if o.deadline and o.deadline < today_iso else '' }}">{{ o.deadline|ru_date if o.deadline else 'без срока' }}</span><span class="mute">{{ names.get(o.assignee_id) or '' }}</span></span></a>{% endfor %}
  {% if not cols[s] %}<div class="empty">Пусто</div>{% endif %}
</div>{% endfor %}
</div>
<script>
(function(){var drag=null;
document.querySelectorAll('.bcard').forEach(function(c){c.addEventListener('dragstart',function(e){drag=c;e.dataTransfer.setData('text/plain',c.dataset.id);c.classList.add('drag')});c.addEventListener('dragend',function(){c.classList.remove('drag')})});
document.querySelectorAll('.bcol').forEach(function(col){col.addEventListener('dragover',function(e){e.preventDefault();col.classList.add('over')});col.addEventListener('dragleave',function(){col.classList.remove('over')});
 col.addEventListener('drop',function(e){e.preventDefault();col.classList.remove('over');if(!drag)return;var f=new FormData();f.append('status',col.dataset.status);f.append('_csrf','{{ csrf_token() }}');
  fetch('/api/order/'+drag.dataset.id+'/move',{method:'POST',body:f}).then(function(r){return r.json()}).then(function(j){if(j.ok)location.reload();else alert(j.msg||'Не удалось')}).catch(function(){alert('Ошибка сети')})})});})();
</script>
{% elif view == 'security' %}
<div class="grid">
  <div class="box"><h2>Двухфакторный вход (2FA)</h2>
    {% if enabled %}<p><b style="color:var(--accent)">Включён.</b> При входе нужен код из приложения-аутентификатора.</p>
      <form method="post" action="{{ url_for('security_page') }}"><input type="hidden" name="action" value="disable">
        <label>Пароль для отключения</label><input type="password" name="password" required><button>Отключить 2FA</button></form>
    {% else %}
      <p class="mute">Добавьте ключ вручную в Google Authenticator, Microsoft Authenticator или FreeOTP: выберите «Ввести ключ» и вставьте код ниже.</p>
      <label>Ключ</label><input readonly value="{{ secret }}" onclick="this.select()">
      <p class="mute">Ссылка для приложения: <a href="{{ otpauth }}">{{ otpauth }}</a></p>
      <form method="post" action="{{ url_for('security_page') }}"><input type="hidden" name="action" value="enable"><input type="hidden" name="secret" value="{{ secret }}">
        <label>Код из приложения (6 цифр)</label><input name="code" inputmode="numeric" required placeholder="000000"><button>Включить 2FA</button></form>
    {% endif %}
    <h2 style="margin-top:24px">Сессия</h2><p class="mute">Срок входа — {{ hours }} ч (меняется в Настройках, после перезапуска).</p>
    <form method="post" action="{{ url_for('security_page') }}"><input type="hidden" name="action" value="logout_all">
      <button class="ghost" style="color:var(--ink)">Завершить все сессии</button></form>
    <p class="mute" style="margin-top:8px">Смена пароля сотрудника тоже завершает все его сессии, кроме текущей.</p>
  </div>
  <div class="box"><h2>Журнал входов</h2><p class="mute">Неудачных попыток за сутки: <b style="color:{{ 'var(--warn)' if fails else 'inherit' }}">{{ fails }}</b></p>
    <div class="wrap"><table><tr><th>Когда</th><th>Логин</th><th>IP</th><th>Итог</th><th>Примечание</th></tr>
    {% for r in rows %}<tr><td class="mute" style="white-space:nowrap">{{ r.at }}</td><td>{{ r.username }}</td><td class="mute">{{ r.ip }}</td>
      <td>{{ '✔' if r.ok else '✖' }}</td><td class="mute">{{ r.note or '' }}</td></tr>{% endfor %}</table></div>
    {% if not rows %}<div class="empty">Записей пока нет.</div>{% endif %}</div>
</div>
{% elif view == 'owner' %}
<p class="mute">Раздел владельца: здесь вы генерируете лицензионные ключи и проверяете их.</p>
<div class="grid">
  <form class="box" method="post" action="{{ url_for('owner_keygen') }}" style="margin-bottom:0"><h2>Сгенерировать ключ</h2>
    <p class="mute">Ключ получит покупатель. Его Machine ID показан в разделе «Лицензии».</p>
    <label>Machine ID покупателя</label><input name="machine" required placeholder="26bd6a2735a19e777cde01d1">
    <label>Срок (дней)</label><input name="days" type="number" value="365" min="1" required>
    <label>Пароль приватного ключа</label><input type="password" name="password" required>
    <button>Сгенерировать</button></form>
  <div>
    <div class="box"><h2>Приватный ключ</h2>
      <p class="path" style="margin:0 0 4px">{{ key_path or 'не найден' }}</p>
      <form method="post" action="{{ url_for('owner_keyfile') }}" enctype="multipart/form-data">
        <label>Файл ключа (owner_private.pem)</label><input type="file" name="keyfile" required>
        <label>Пароль приватного ключа</label><input type="password" name="password" required>
        <button>Загрузить</button></form>
      <p class="mute" style="margin-bottom:0">Файл сохранится в папку данных как owner_private.pem.</p></div>
    <div class="box"><h2>Режим только чтения</h2>
      <p class="mute" style="margin-top:0">Для поддержки: страницы открываются, но изменения не сохраняются.</p>
      <p>Сейчас: {% if readonly %}<b style="color:var(--accent)">включён</b>{% else %}<b>выключен</b>{% endif %}</p>
      <form method="post" action="{{ url_for('owner_readonly') }}" style="margin:0">
        <input type="hidden" name="on" value="{{ 0 if readonly else 1 }}">
        <button{% if readonly %} class="ghost" style="color:var(--warn)"{% endif %}>{{ 'Выключить' if readonly else 'Включить' }}</button></form></div>
  </div>
</div>
{% if key_info %}<div class="box"><h2>Ключ сгенерирован</h2>
  <p class="mute" style="margin-top:0">Machine ID: <code>{{ key_info.machine }}</code> · срок до <b>{{ key_info.expiry }}</b></p>
  <pre class="path" id="newkey" style="background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;white-space:pre-wrap">{{ key_info.key }}</pre>
  <button type="button" onclick="navigator.clipboard.writeText(document.getElementById('newkey').textContent)">Копировать</button></div>{% endif %}
<div class="box"><h2>Проверить ключ</h2>
  {% if verify_info %}<p class="alert {{ 'soon' if verify_info.ok else 'late' }}" style="margin-top:0">{{ verify_info.text }}</p>{% endif %}
  <form method="post" action="{{ url_for('owner_verify') }}">
    <label>Ключ</label><textarea name="key" rows="3" required style="font-family:Consolas,monospace"></textarea>
    <label>Machine ID (необязательно)</label><input name="machine" placeholder="если пусто — эта машина">
    <button>Проверить</button></form></div>
<div class="box wrap"><h2>Журнал действий владельца</h2>
  {% if log_rows %}<table><tr><th>Когда</th><th>Кто</th><th>Действие</th><th>Машина</th><th>Срок</th><th>Ключ</th><th>Примечание</th></tr>
  {% for r in log_rows %}<tr><td class="mute" style="white-space:nowrap">{{ r.at or '' }}</td><td>{{ r.who or '' }}</td><td>{{ r.action or '' }}</td>
    <td class="path">{{ r.machine or '—' }}</td><td>{{ r.expiry or r.days or '—' }}</td><td class="path">{{ r.key_hash or '—' }}</td><td class="mute">{{ r.note or '' }}</td></tr>{% endfor %}</table>
  {% else %}<div class="empty">Пока нет записей.</div>{% endif %}</div>

{% elif view == 'license' %}
<div class="grid">
  <div class="box" style="margin-bottom:0"><h2>Подписка и лицензии</h2>
    <div class="kpi"><div><span>Статус</span><b style="color:{{ 'var(--warn)' if st != 'licensed' else 'var(--accent)' }}">{{ status_title }}</b></div>
      {% for k, v in facts %}<div><span>{{ k }}</span><b>{{ v }}</b></div>{% endfor %}</div>
    {% if note %}<p class="alert late">{{ note }}</p>{% endif %}
    <p class="mute" style="margin-bottom:0">Идентификатор этой машины: <code id="licmid">{{ mid }}</code>
      <button type="button" class="ghost" style="color:var(--ink)" onclick="navigator.clipboard.writeText(document.getElementById('licmid').textContent)">Копировать</button></p></div>
  <div>
    <form class="box" method="post"><h2>Пробный период</h2>
      <p class="mute" style="margin-top:0">Сколько дней даётся новой установке.</p>
      <input type="hidden" name="action" value="set_trial">
      <label>Срок (дней)</label><input name="trial_days" type="number" value="{{ info.get('days', 14) if info is mapping and info.get('days') is not none else 14 }}" min="1">
      <button>Сохранить</button></form>
    <div class="box"><h2>Сброс</h2>
      <p class="mute" style="margin-top:0">Начнёт пробный период заново и снимет ключ.</p>
      <form method="post" style="margin:0" onsubmit="return confirm('Сбросить лицензию и начать пробный период заново?')">
        <input type="hidden" name="action" value="reset">
        <button class="ghost" style="color:var(--warn)">Сбросить лицензию</button></form></div>
  </div>
</div>
<p class="mute">Покупатель вводит ключ на странице «Подписка» при входе. Ключи генерируются в разделе «Владелец».</p>

{% elif view == 'diagnostics' %}
<div class="box"><h2>Система</h2>
  <div class="kpi">
    <div><span>Адрес</span><b>{{ d.sys.host }}:{{ d.sys.port }}</b></div>
    <div><span>Работает без перезапуска</span><b>{{ d.sys.uptime }}</b></div>
    <div><span>Размер базы</span><b>{{ d.sys.db }}</b></div>
    <div><span>Снимков</span><b>{{ d.sys.backup.count if d.sys.backup else 0 }}</b></div>
    <div><span>Последний снимок</span><b style="font-size:14px">{{ d.sys.backup.at if d.sys.backup else 'нет' }}</b></div>
    <div><span>Размер журнала</span><b>{{ d.sys.log_size }}</b></div>
    <div><span>Источник обновлений</span><b style="font-size:12px;word-break:break-all">{{ d.sys.update_source }}</b></div>
    <div><span>Лицензия</span><b>{{ d.license }}</b></div>
  </div>
  <p class="mute" style="margin-bottom:0">Если снимков нет — проверьте папку снимков и свободное место. Снимок перед обновлением создаётся сам.</p>
</div>
<div class="box"><h2>Состояние файлов</h2>
  <div class="kpi"><div><span>Версия</span><b>{{ d.version }}</b></div><div><span>Лицензия</span><b>{{ d.license }}</b></div><div><span>Записей без файла</span><b style="color:{{ 'var(--warn)' if d.lost else 'inherit' }}">{{ d.lost|length }}</b></div><div><span>Нет старых версий на диске</span><b style="color:{{ 'var(--warn)' if d.missing else 'inherit' }}">{{ d.missing|length }}</b></div>
  <div><span>Файлов на диске проверено</span><b>{{ d.scanned }}</b></div><div><span>Вне базы</span><b>{{ d.orphans|length }}</b></div><div><span>Размер базы</span><b>{{ d.dbsize }}</b></div>
  <div><span>Журнал базы</span><b style="color:{{ 'var(--soon)' if d.journal != 'WAL' else 'inherit' }}">{{ d.journal }}</b></div>
  <div><span>Целостность базы</span><b style="color:{{ 'var(--warn)' if d.integrity != 'целая' else 'inherit' }}">{{ d.integrity }}</b></div>
  <div><span>Свободно на диске данных</span><b style="color:{{ 'var(--warn)' if not d.free_ok else 'inherit' }}">{{ d.free }}</b></div></div>
  <p class="mute" style="margin-bottom:0">Проверка только читает данные и ничего не удаляет.</p>
  <p><a class="btn" href="{{ url_for('diagnostics_bundle') }}">Скачать архив для поддержки</a></p>
  {% if d.journal != 'WAL' %}<p class="alert soon" style="margin:10px 0 0">Журнал базы не WAL. Так бывает на сетевом диске. Это работает, но базу лучше держать на локальном диске.</p>{% endif %}
  {% if not d.free_ok %}<p class="alert late" style="margin:10px 0 0">На диске данных меньше 1 ГБ. Освободите место: без него снимки и файлы не сохранятся.</p>{% endif %}</div>
<div class="box"><h2>Файлы, которых нет на диске</h2>
  {% if d.missing or d.lost %}<div class="wrap"><table><tr><th>Заказ</th><th>Файл</th><th>Путь</th></tr>
  {% for r in d.lost[:200] %}<tr><td>№{{ r.order_id }} {{ r.order_title or '' }}</td><td>{{ r.name }}</td><td class="path">{{ r.path }}</td></tr>{% endfor %}
  {% for r in d.missing[:200] %}<tr><td>{{ r.order_id or '—' }}</td><td>{{ r.fname or r.name }}</td><td class="path">{{ r.path }}</td></tr>{% endfor %}</table></div>
  <p class="mute">Такие файлы уже не открыть. Верните их из снимка или загрузите заново.</p>
  {% else %}<div class="empty">Все файлы на месте.</div>{% endif %}</div>
<div class="box"><h2>Файлы на диске вне базы</h2>
  {% if d.orphans %}<p class="mute">Возможно, положены вручную — панель их не видит.</p><div class="wrap"><table><tr><th>Путь</th></tr>
  {% for p in d.orphans[:200] %}<tr><td class="path">{{ p }}</td></tr>{% endfor %}</table></div>{% if d.truncated %}<p class="mute">Показаны первые 200.</p>{% endif %}
  {% else %}<div class="empty">Лишних файлов нет.</div>{% endif %}</div>

{% else %}
{% set d = due_info(o) %}{% set mgr = user.role in ('manager', 'owner') %}
<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:8px;flex-wrap:wrap">
  <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
    <p style="margin:0"><a href="{{ url_for('index') }}">← Все заказы</a></p>
    {% if d and d[0] == 'late' %}<span class="hpill late" title="Срок заказа">⚠ {{ d[1]|capitalize }}</span>{% endif %}
    {% if not portfolio and not o.archived %}<a class="hpill soon" href="#portfolio" title="Портфолио не добавлено">📷 Портфолио не добавлено</a>{% endif %}
  </div>
  <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:flex-end">
  <div class="taskwrap" id="msgwrap">
    <button type="button" class="taskbtn" id="msgbtn" aria-haspopup="true" aria-expanded="false" title="Сообщение клиенту">💬 Клиенту</button>
    <div class="taskpop" id="msgpop" role="dialog" aria-label="Сообщить клиенту" style="min-width:0;width:min(420px,calc(100vw - 24px))">
      <div style="display:flex;align-items:center;gap:6px;margin-bottom:6px"><b style="flex:1">Сообщить клиенту</b><button type="button" class="tclose" id="msgclose" title="Закрыть">✕</button></div>
      <p class="mute" style="margin:0 0 8px;font-size:12px;overflow-wrap:anywhere">E-mail: {{ cl.email or 'не указан' }} · Telegram: {{ cl.telegram or '—' }} · WhatsApp: {{ cl.whatsapp or '—' }}{% if cl.telegram and not cl.telegram.lstrip('-').isdigit() %}<br>Чтобы бот отправлял сам, укажите в карточке клиента числовой chat_id вместо имени.{% endif %}</p>
      {% if mgr %}
      <form method="post" action="{{ url_for('order_notify', oid=o.id) }}" style="margin:0" id="msgform">
        <label>Готовый текст</label>
        <select onchange="var t=this.form.querySelector('textarea[name=text]');var m={{ notify_texts|tojson }};t.value=m[this.value]||t.value">
          <option value="approve">Материалы готовы к согласованию</option><option value="ready">Заказ готов</option>
          <option value="remind">Напоминание о сроке</option><option value="debt">Напоминание об оплате</option>
          <option value="custom">Своё сообщение</option></select>
        <label>Текст</label><textarea id="msgtext" name="text" rows="5" style="width:100%;min-width:0">{{ notify_texts.custom }}</textarea>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
          <button name="channel" value="email" style="margin:0;flex:none">✉ На почту</button>
          <button name="channel" value="tg" formtarget="_blank" class="ghost" style="color:var(--ink);margin:0;flex:none" title="Отправит ботом, если у клиента числовой chat_id. Иначе скопирует текст и откроет чат">Telegram</button>
          <button name="channel" value="wa" formtarget="_blank" class="ghost" style="color:var(--ink);margin:0;flex:none" title="Скопирует текст и откроет чат">WhatsApp</button>
          <button type="button" id="msgcopy" class="ghost" style="color:var(--ink);margin:0;flex:none">📋 Скопировать текст</button></div>
        <p class="mute" id="msgcopyok" style="display:none;margin:6px 0 0">Текст скопирован. Вставьте его в чат.</p>
      </form>
      {% if notify_url %}<p style="margin:8px 0 0"><a href="{{ notify_url }}" target="_blank" rel="noopener">Открыть чат с клиентом →</a></p>{% endif %}
      {% if outbox %}<details style="margin-top:8px"><summary class="mute" style="cursor:pointer">Журнал отправок ({{ outbox|length }})</summary><div style="overflow-x:auto"><table><tr><th>Когда</th><th>Куда</th><th>Событие</th><th>Итог</th><th>Ответ</th><th>Кто</th><th></th></tr>
      {% for m in outbox %}<tr><td class="mute" style="white-space:nowrap">{{ m.created[:16] }}</td><td>{{ CHANNEL_LABELS.get(m.channel, m.channel or '') }}</td><td>{{ EVENT_LABELS.get(m.event, m.event or '') }}</td><td title="{{ m.error or '' }}">{{ '✔' if m.status == 'ok' else ('✎' if m.status == 'manual' else '✖ ' ~ (m.error or 'ошибка')) }}</td><td>{% if m.replied %}<span title="{{ m.replied_at or '' }}">✔</span>{% else %}<form method="post" action="{{ url_for('order_replied', oid=o.id) }}" style="display:inline"><button class="ghost" style="padding:0 4px;font-size:11px;margin:0" title="Отметить, что клиент ответил">ответил</button></form>{% endif %}</td><td class="mute">{{ m.who or '' }}</td><td><form method="post" action="{{ url_for('outbox_resend', oid=o.id, mid=m.id) }}" style="display:inline" {% if m.channel != 'email' %}target="_blank"{% endif %}><button class="ghost" style="padding:0 4px;font-size:11px;margin:0" title="Повторить отправку">↻</button></form></td></tr>{% endfor %}</table></div></details>{% endif %}
      {% else %}
      <form method="post" action="{{ url_for('add_message', oid=o.id) }}" style="margin:0">
        <textarea id="msgtext" name="text" rows="3" required placeholder="Напишите клиенту…" style="width:100%;min-width:0"></textarea>
        <div style="display:flex;justify-content:flex-end;margin-top:6px"><button type="submit">Отправить</button></div>
      </form>
      {% endif %}
    </div>
  </div>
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
</div>
<script>
document.addEventListener('DOMContentLoaded',function(){var b=document.getElementById('taskbtn'),x=document.getElementById('sec-tasks');if(!b||!x)return;
function set(o){x.classList.toggle('collapsed',!o);b.setAttribute('aria-expanded',o);if(o)try{x.scrollIntoView({behavior:'smooth',block:'start'})}catch(e){}}
b.addEventListener('click',function(e){e.stopPropagation();set(x.classList.contains('collapsed'));});
if(location.hash==='#sec-tasks')set(true);});
document.addEventListener('DOMContentLoaded',function(){var KEY='collapse:';
function apply(el,collapsed){el.classList.toggle('collapsed',collapsed);var btn=el.querySelector('.collapse-btn');if(btn){btn.setAttribute('aria-expanded',collapsed?'false':'true');btn.textContent=collapsed?'▸':'▾';}}
function load(el){if(!el.id)return;var saved=null;var srv=window.UI_PREFS&&window.UI_PREFS[el.id];if(srv==='1'||srv==='0')saved=srv;else try{saved=localStorage.getItem(KEY+el.id)}catch(e){}var collapsed=saved==='1';if(location.hash==='#'+el.id)collapsed=false;apply(el,collapsed);}
document.querySelectorAll('.fsec.collapsible,.collapsible').forEach(function(el){if(!el.querySelector('.collapse-btn'))return;load(el);var btn=el.querySelector('.collapse-btn');btn.addEventListener('click',function(e){e.stopPropagation();var collapsed=!el.classList.contains('collapsed');apply(el,collapsed);try{localStorage.setItem(KEY+el.id,collapsed?'1':'0')}catch(e){}if(window.uiSave)uiSave(el.id,collapsed?'1':'0');});});
window.addEventListener('hashchange',function(){var id=location.hash.replace('#','');var el=document.getElementById(id);if(el&&(el.classList.contains('fsec')||el.classList.contains('collapsible'))&&el.querySelector('.collapse-btn')){apply(el,false);try{localStorage.setItem(KEY+id,'0')}catch(e){}if(window.uiSave)uiSave(id,'0');}});});
(function(){var w=document.getElementById('msgwrap'),btn=document.getElementById('msgbtn'),cls=document.getElementById('msgclose');if(!w||!btn)return;
btn.addEventListener('click',function(e){e.stopPropagation();var on=!w.classList.contains('pinned');w.classList.remove('closed');w.classList.toggle('pinned',on);btn.setAttribute('aria-expanded',on?'true':'false');if(on){var t=document.getElementById('msgtext');if(t)setTimeout(function(){t.focus()},50);}});
if(cls)cls.addEventListener('click',function(e){e.stopPropagation();w.classList.remove('pinned');w.classList.add('closed');btn.setAttribute('aria-expanded','false');});
w.addEventListener('mouseenter',function(){w.classList.remove('closed');});
if(location.hash==='#msg'){w.classList.add('pinned');btn.setAttribute('aria-expanded','true');}
function copyText(v){try{if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(v);return true}}catch(e){}try{var a=document.createElement('textarea');a.value=v;a.style.position='fixed';a.style.opacity='0';document.body.appendChild(a);a.select();var r=document.execCommand('copy');document.body.removeChild(a);return r}catch(e){return false}}
function showCopied(ok){var s=document.getElementById('msgcopyok');if(!s)return;s.style.display='inline';s.textContent=ok?'Текст скопирован. Вставьте его в чат.':'Не удалось скопировать — выделите текст и нажмите Ctrl+C';setTimeout(function(){s.style.display='none'},4000)}
var cbtn=document.getElementById('msgcopy');
if(cbtn)cbtn.addEventListener('click',function(e){e.stopPropagation();var t=document.getElementById('msgtext');showCopied(copyText(t?t.value:''));});
var mform=document.getElementById('msgform');
if(mform)mform.addEventListener('submit',function(e){var b=e.submitter;if(!b||(b.value!=='tg'&&b.value!=='wa'))return;var t=document.getElementById('msgtext');if(!t||!t.value)return;e.preventDefault();copyText(t.value);var h=document.createElement('input');h.type='hidden';h.name='channel';h.value=b.value;mform.appendChild(h);HTMLFormElement.prototype.submit.call(mform);});
})();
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
          {% if list and o.archived and user.role in ('manager', 'owner') %}<form method="post" action="{{ url_for('section_pack', oid=o.id, kind=kind) }}" style="display:inline" onsubmit="return confirm('Сжать все файлы раздела в один ZIP в этой же папке? Исходные файлы будут удалены.')"><button class="tl" title="Сжать все файлы раздела в один ZIP в этой же папке и удалить исходники">🗜 Сжать всё</button></form>{% endif %}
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
        {% if user.role in ('manager', 'owner') %}{% if o.archived %}<button name="action" value="pack" class="plain" onclick="return confirm('Сжать выбранные файлы в один ZIP в этой же папке? Исходные файлы будут удалены.')" title="Все выбранные файлы в один ZIP, исходники удаляются">🗜 В один ZIP</button>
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
              {% if user.role in ('manager', 'owner') %}{% if f.name.lower().endswith('.zip') %}<form method="post" action="{{ url_for('files_bulk', oid=o.id) }}" onsubmit="return confirm('Распаковать архив в эту же папку? Сам архив будет удалён.')"><input type="hidden" name="ids" value="{{ f.id }}"><input type="hidden" name="action" value="unpack"><button>📦 Распаковать</button></form>
              {% elif o.archived %}<form method="post" action="{{ url_for('files_bulk', oid=o.id) }}" onsubmit="return confirm('Сжать файл в ZIP в этой же папке? Исходный файл будет удалён.')"><input type="hidden" name="ids" value="{{ f.id }}"><input type="hidden" name="action" value="pack_each"><button>🗜 Сжать в ZIP</button></form>{% endif %}{% endif %}
              {% if kind != 'source' and 'source' in target_kinds %}<form method="post" action="{{ url_for('files_bulk', oid=o.id) }}"><input type="hidden" name="ids" value="{{ f.id }}"><input type="hidden" name="action" value="copy"><input type="hidden" name="target" value="source"><button>➕ В исходники портфолио</button></form>{% endif %}
              <form method="get" action="{{ url_for('preflight_page', fid=f.id) }}"><button>🔍 Техконтроль макета</button></form>
              {% if user.role in ('manager', 'owner') %}<form method="get" action="{{ url_for('compare_versions', fid=f.id) }}"><button>🆚 Сравнить версии</button></form>{% endif %}
              {% if may_delete and not o.archived %}<form method="post" action="{{ url_for('file_rename', fid=f.id) }}"><input type="hidden" name="name"><button type="button" data-name="{{ f.name }}" onclick="renameFile(this)">✎ Переименовать</button></form>
              <form method="post" action="{{ url_for('delete_file', fid=f.id) }}" onsubmit="return confirm('Удалить файл?')"><button class="danger">🗑 Удалить</button></form>{% endif %}
            </div></details>
          </div>
        </div>{% endfor %}
      </div>
      {% else %}<div class="empty">{{ hint }}</div>{% endif %}
      {% if may_upload and not o.archived %}<form class="dropform" method="post" action="{{ url_for('upload', oid=o.id, kind=kind) }}" enctype="multipart/form-data">
        <div class="drop"><span>⬆ Перетащите файлы в этот раздел или выберите:</span><input type="file" name="files" multiple><input type="file" name="files" accept="image/*" capture="environment" aria-label="Снять фото на телефон" style="max-width:210px"><button>Загрузить</button>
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
        <td class="mute">{{ t.due|ru_date }}</td>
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
      {{ cphoto(cl, 'ph') }}
      <div><b>{% if mgr %}<a href="{{ url_for('client', cid=cl.id) }}">{{ cl.name }}</a>{% else %}{{ cl.name }}{% endif %}</b>
        {% if cl.regular %} <span class="st star">★ Постоянный</span>{% endif %}
        {% if mgr %}<p class="mute">{{ cl.phone or 'Телефон не указан' }}<br>{{ cl.email or 'E-mail не указан' }}
          {% if cl.telegram %}<br>Telegram: <a href="{{ url_for('client_chat', cid=cl.id, kind='tg') }}">{{ cl.telegram }}</a>{% endif %}
          {% if cl.whatsapp %}<br>WhatsApp: <a href="{{ url_for('client_chat', cid=cl.id, kind='wa') }}">{{ cl.whatsapp }}</a>{% endif %}</p>
        {% if cl.notes %}<p style="white-space:pre-wrap;margin:0">{{ cl.notes }}</p>{% endif %}{% endif %}</div></div></div>{% endif %}
    {% if mgr %}<details class="box paybox" id="paybox-{{ o.id }}">
      <summary><h2>💰 Оплата</h2><span class="mute paybox-summeta">{{ o.amount|money }} · оплачено {{ paid|money }} · остаток {{ (o.amount - paid)|money }}</span></summary>
      <div class="paybox-body">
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
      <p style="margin-bottom:0"><a class="tl" href="{{ url_for('quote_page', oid=o.id) }}" style="display:inline-block;margin-top:10px;padding:5px 10px;border:1px solid var(--line);border-radius:5px">🖨 {{ o.quote_kind or 'КП' }} {{ o.quote_no or '' }}</a> <span class="st">{{ o.quote_status or 'Черновик' }}</span>
        <a class="tl" href="{{ url_for('quote_doc', oid=o.id) }}" style="margin-left:6px">Документ</a> · <a href="{{ url_for('quote_pdf', oid=o.id) }}">PDF</a>
        · <a href="{{ url_for('act_pdf', oid=o.id) }}">Акт</a></p>
      {% if pay_url %}<p class="mute" style="margin:4px 0 0">Ссылка на оплату: <input readonly value="{{ pay_url }}" onclick="this.select()" style="font-size:12px"></p>
      <p style="margin:8px 0 0"><img src="{{ url_for('pay_qr', token=pay_token) }}" alt="QR-код для оплаты" width="140" height="140" style="border:1px solid var(--line);border-radius:8px;background:#fff;padding:4px"></p>
      {% else %}<p class="mute" style="margin:4px 0 0"><a href="{{ url_for('pay_page', token=pay_token) }}" target="_blank">Страница оплаты для клиента</a> · шаблон ссылки задаётся в Настройках</p>{% endif %}
      <form method="post" action="{{ url_for('order_pay_new', oid=o.id) }}" style="margin-top:6px" onsubmit="return confirm('Старая ссылка и QR-код перестанут работать. Выпустить новую?')"><span class="mute">Ссылка действует до {{ pay_until }}</span> <button class="ghost" style="margin:0 0 0 6px">Новая ссылка</button></form>
      <h2 style="margin-top:18px">Затраты и маржа</h2>
      {% if costs %}<table><tr><th>Затрата</th><th>Сумма</th><th></th></tr>
      {% for c in costs %}<tr><td>{{ c.title }}</td><td>{{ c.amount|money }}</td><td><form method="post" action="{{ url_for('cost_delete', cid=c.id) }}"><button class="ghost">✕</button></form></td></tr>{% endfor %}</table>{% endif %}
      <form method="post" action="{{ url_for('cost_add', oid=o.id) }}" class="row" style="margin-top:8px"><input name="title" placeholder="Материалы, подрядчик, доставка" required><input name="amount" placeholder="Сумма" style="max-width:120px"><button style="margin:0;flex:none">+</button></form>
      <p class="mute" style="margin:8px 0 0">Время по таймерам: {{ margin.hours|round(2) }} ч{% if margin.rate %} · {{ margin.rate|money }}/ч = {{ margin.time_cost|money }}{% endif %}{% if margin.extra %} · затраты {{ margin.extra|money }}{% endif %}<br>
        Себестоимость: <b>{{ margin.cost|money }}</b> · маржа: <b style="color:{{ 'var(--warn)' if margin.margin < 0 else 'var(--accent)' }}">{{ margin.margin|money }}</b></p></div></details>
      <script>(function(){var d=document.getElementById('paybox-{{ o.id }}');if(!d)return;var k='paybox-{{ o.id }}';try{d.open=localStorage.getItem(k)!=='0';}catch(e){d.open=true;}d.addEventListener('toggle',function(){try{localStorage.setItem(k,d.open?'1':'0');}catch(e){}});})();</script>{% endif %}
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
      <label>Повтор каждые, дней (0 — не повторять; копия создаётся после сдачи)</label><input name="repeat_days" inputmode="numeric" value="{{ o.repeat_days or 0 }}" style="max-width:120px">
      <button>Сохранить</button><p class="mute">Создан {{ o.created }}</p><p class="path">{{ base }}</p></form>
    <form method="post" action="{{ url_for('order_repeat', oid=o.id) }}" class="row" style="margin-bottom:12px">
      <input name="days" inputmode="numeric" value="{{ o.repeat_days or 7 }}" aria-label="Срок копии, дней" style="max-width:120px">
      <button class="ghost" style="color:var(--ink);margin:0">Создать копию заказа (задачи и КП переносятся)</button></form>
    <form method="post" action="{{ url_for('open_folder', oid=o.id) }}"><button class="ghost" style="margin-bottom:12px">Открыть папку заказа</button></form>
    {% if user.role in ('manager', 'owner') %}<form method="post" action="{{ url_for('share_order', oid=o.id) }}"><button class="ghost" style="margin-bottom:12px">Поделиться с клиентом (ссылка)</button></form>{% endif %}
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
    <form method="post" action="{{ url_for('order_template_save', oid=o.id) }}"><button class="ghost" style="margin-bottom:12px" title="Сохранить описание, задачи и позиции КП как шаблон">📋 В шаблоны</button></form>
    <form method="post" action="{{ url_for('export_order', oid=o.id) }}"><button class="ghost" style="margin-bottom:12px">Экспорт в ZIP</button></form>
    <form method="post" action="{{ url_for('delete_order', oid=o.id) }}" onsubmit="return confirm('Удалить заказ и все его файлы на диске?')"><button class="ghost">Удалить заказ вместе с папкой</button></form>
    <div class="box" style="margin-top:20px"><h2>📦 Архив</h2><p class="mute">{{ arch_note }}</p>
      <form method="post" action="{{ url_for('order_archive', oid=o.id) }}" onsubmit="return confirm('Отправить заказ в архив? Файлы переедут в папку архива, заказ можно будет восстановить.')"><button>Отправить в архив</button></form>
      <form method="post" action="{{ url_for('order_keep', oid=o.id) }}"><button class="ghost" style="margin-top:8px">{{ 'Снять закрепление' if o.keep else 'Не архивировать автоматически' }}</button></form></div>
    {% else %}
    <div class="box"><h2>Заказ №{{ o.id }}: {{ o.title }}</h2>
      <p class="mute">Срок: {{ o.deadline|ru_date }}<br>Статус: <span class="st st-{{ o.status }}">{{ o.status }}</span></p>
      <p style="white-space:pre-wrap">{{ o.description or 'Описание не заполнено.' }}</p>
      {% if o.archived %}{% elif o.status != 'Выполнен' %}<form method="post" action="{{ url_for('set_status', oid=o.id) }}" class="row">
        <select name="status">{% for s in ['В работе', 'На проверке'] %}<option {{ 'selected' if s == o.status }}>{{ s }}</option>{% endfor %}</select><button style="margin:0">Сменить статус</button></form>
      {% else %}<p class="mute">Заказ принят менеджером.</p>{% endif %}
    </div>
    {% endif %}
    <div class="box" style="margin-top:16px"><h2>История изменений</h2>
      {% if mgr %}<p style="margin:0 0 8px"><a href="{{ url_for('audit_page', entity='order', eid=o.id) }}">Весь журнал по заказу →</a></p>{% endif %}
      {% if audit_rows %}<div class="wrap"><table><tr><th>Когда</th><th>Кто</th><th>Действие</th><th>Было → стало</th><th>Примечание</th></tr>
      {% for a in audit_rows %}<tr><td class="mute" style="white-space:nowrap">{{ a.at }}</td><td>{{ a.username or '—' }}</td><td>{{ a.action }}</td><td class="mute">{{ a.old_value or '' }}{% if a.new_value %} → {{ a.new_value }}{% endif %}</td><td class="mute">{{ a.note or '' }}</td></tr>{% endfor %}</table></div>
      {% else %}<div class="empty">Изменений пока нет.</div>{% endif %}
    </div>
  </div>
</div>
{% endif %}
</main>
{% if user %}<script>
(function(){
 if(!('Notification' in window))return;
 var KEY='notif_last',last=null;try{last=localStorage.getItem(KEY)}catch(e){}
 function poll(){if(document.hidden)return;
  fetch('/api/notif',{cache:'no-store'}).then(function(r){return r.json()}).then(function(j){
   if(!j||typeof j.n!=='number')return;
   if(last!==null&&j.n>Number(last)&&Notification.permission==='granted'&&j.title){
    try{new Notification('Панель заказов',{body:j.title,tag:'orders'})}catch(e){}}
   last=j.n;try{localStorage.setItem(KEY,String(last))}catch(e){}}).catch(function(){})}
 setTimeout(poll,3000);setInterval(poll,60000);
 window.askNotify=function(){if(Notification.permission!=='granted')Notification.requestPermission().then(function(p){if(p==='granted')poll()});else alert('Уведомления уже включены')};
})();
</script>
<script>
document.addEventListener('keydown',function(e){
 if(e.ctrlKey||e.metaKey||e.altKey)return;
 var t=e.target||{};if(t.tagName==='INPUT'||t.tagName==='TEXTAREA'||t.tagName==='SELECT'||t.isContentEditable)return;
 if(e.key==='/'){var q=document.querySelector('input[name="q"]');if(q){e.preventDefault();q.focus();q.select();}}
 else if(e.key==='n'||e.key==='т'){var d=document.getElementById('newdlg');if(d&&d.showModal){e.preventDefault();d.showModal();}}
 else if(e.key==='g'||e.key==='п'){location.href='/';}
});
</script>{% endif %}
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
    function send(files){if(!files||!files.length)return;var fd=new FormData();fd.append('_csrf','{{ csrf_token() }}');for(var i=0;i<files.length;i++)fd.append('files',files[i]);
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
{% if feed is defined %}<div class="box" id="chat" style="margin-top:12px">
  <h2>История общения</h2>
  <div style="max-height:260px;overflow-y:auto;border:1px solid #ddd;border-radius:8px;padding:8px;margin:8px 0">
  {% for it in feed %}{% if it.kind == 'msg' %}<div style="padding:4px 8px;margin:4px 0;border-radius:8px;max-width:85%;{% if it.author_type=='manager' %}margin-left:auto;background:#e8f0fe{% else %}background:#f1f1f1{% endif %}">
    <b>{{ it.author }}</b> <span class="mute">{{ it.at }}</span><br>{{ it.text }}</div>{% else %}<div class="mute" style="font-size:12px;margin:6px 0;padding:4px 8px;border-left:3px solid var(--line)" title="{{ it.text }}">
    {{ '✔' if it.status == 'ok' else ('✎' if it.status == 'manual' else '✖') }} {{ it.label }} · {{ it.at[:16] }}{% if it.error %} · {{ it.error }}{% endif %}</div>{% endif %}{% endfor %}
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
<style>
.kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(148px,1fr));gap:10px;margin:0 0 16px}
.kpi>div{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:12px 14px;box-shadow:var(--shadow)}
.kpi span{display:block;font-size:12px;color:var(--mute)}.kpi b{font-size:20px;letter-spacing:-.01em}
.board{display:grid;grid-template-columns:repeat(4,minmax(230px,1fr));gap:12px;overflow-x:auto;padding-bottom:8px}
.bcol{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:10px;min-height:150px}
.bcol.over{outline:2px dashed var(--accent);outline-offset:2px}
.bcol h3{font-size:14px;margin:2px 0 10px;display:flex;justify-content:space-between;gap:8px}
.bcard{display:flex;flex-direction:column;gap:4px;padding:10px;border:1px solid var(--line);border-radius:8px;margin-bottom:8px;background:var(--bg);color:var(--ink);cursor:grab}
.bcard:hover{text-decoration:none;border-color:color-mix(in srgb,var(--accent) 45%,var(--line))}
.bcard.drag{opacity:.45}.bcard .bmeta{display:flex;justify-content:space-between;gap:6px;font-size:12px;color:var(--mute)}
.savedf{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:0 0 10px}
.chip{display:inline-flex;align-items:center;gap:2px;border:1px solid var(--line);border-radius:99px;padding:2px 4px 2px 10px;background:var(--panel);font-size:13px}
.chip form{margin:0}.chip .x{margin:0;padding:0 6px;background:transparent;color:var(--mute);box-shadow:none}
.savef{display:flex;gap:4px;margin:0}.savef input{width:160px;padding:5px 8px}.savef button{margin:0;padding:5px 10px;font-size:13px}
.pager{display:flex;gap:8px;align-items:center;margin-top:12px;flex-wrap:wrap}.pager .off{opacity:.4;pointer-events:none}
.mnav{display:none}
@media(max-width:860px){
  .mnav{display:flex;position:fixed;left:0;right:0;bottom:0;z-index:60;background:var(--panel);border-top:1px solid var(--line);padding:6px 4px calc(6px + env(safe-area-inset-bottom))}
  .mnav a,.mnav button{flex:1;text-align:center;font-size:11px;color:var(--mute);padding:4px 2px;display:flex;flex-direction:column;gap:2px;align-items:center;margin:0;background:transparent;border:0;box-shadow:none;font-weight:400}
  .mnav a.cur{color:var(--accent)}.mnav b{font-size:17px;font-weight:400;line-height:1.1}
  main{padding:14px 12px calc(88px + env(safe-area-inset-bottom))}
  .board{grid-template-columns:repeat(4,86vw)}
  th,td{padding:8px 6px}
  input,select,textarea,button{font-size:16px}
  .filters>*{min-width:0}
  header{padding:10px 14px}
}
@media print{.mnav,.burger,header{display:none!important}main{padding:0}}
</style>
{% if user and view not in ('login', 'setup') %}<nav class="mnav" aria-label="Быстрая навигация">
  <a href="{{ url_for('index') }}" class="{{ 'cur' if request.endpoint in ('index', 'order') }}"><b>📋</b>Заказы</a>
  <a href="{{ url_for('today_page') }}" class="{{ 'cur' if request.endpoint == 'today_page' }}"><b>🔥</b>Сроки</a>
  <a href="{{ url_for('board_page') }}" class="{{ 'cur' if request.endpoint == 'board_page' }}"><b>🗂</b>Доска</a>
  <a href="{{ url_for('tasks_page') }}" class="{{ 'cur' if request.endpoint == 'tasks_page' }}"><b>✅</b>Задачи</a>
  <button type="button" onclick="document.getElementById('burger').click()"><b>☰</b>Меню</button>
</nav>{% endif %}
<script>if('serviceWorker' in navigator){navigator.serviceWorker.register('/sw.js').catch(function(){})}</script>
</body></html>"""


MEI_MARKER = ".orderspanel_mei"                 # метка только наших распакованных копий

def cleanup_temp_dirs(max_age=24 * 3600):
    """Убирает старые папки _MEI*, которые оставила наша программа.
    Чужие папки не трогает: у них нет метки. Занятую папку нельзя переименовать,
    поэтому работающая копия остаётся на месте."""
    if not FROZEN: return
    import tempfile
    try: (Path(sys._MEIPASS) / MEI_MARKER).write_text("OrdersPanel", encoding="utf-8")
    except (AttributeError, OSError): return
    now = time.time()
    try: dirs = list(Path(tempfile.gettempdir()).glob("_MEI*"))
    except OSError: return
    for d in dirs:
        try:
            if not (d / MEI_MARKER).is_file() or now - d.stat().st_mtime < max_age: continue
            moved = d.with_name(d.name + ".del")
            d.rename(moved)                      # занятую папку Windows переименовать не даст
            shutil.rmtree(moved, ignore_errors=True)
        except OSError: continue

def free_port(host, port):
    import socket
    for p in range(port, port + 20):
        with socket.socket() as sk:
            if sk.connect_ex(("127.0.0.1", p)) != 0: return p
    return port

INSTANCE = None                     # дескриптор мьютекса держим до выхода из программы
WINDOW_TITLE = "Панель заказов"     # заголовок окна программы
INSTANCE_FILE = DATA_ROOT / "instance.json"     # порт запущенной копии из этой папки

def _pid_alive(pid):
    """Процесс с таким номером ещё работает?"""
    if os.name != "nt": return False
    try:
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))     # PROCESS_QUERY_LIMITED_INFORMATION
        if not h: return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok) and code.value == 259                               # STILL_ACTIVE
    except Exception:
        return False

def already_running():
    """True, если копия программы из этой папки уже запущена. Мьютекс не даёт открыть вторую
    копию: она держит exe и мешает обновлению."""
    global INSTANCE
    if os.name != "nt": return False
    try:
        import ctypes
        ctypes.windll.kernel32.SetLastError(0)
        name = "OrdersPanel_" + hashlib.md5(str(BASE).lower().encode("utf-8")).hexdigest()[:16]
        INSTANCE = ctypes.windll.kernel32.CreateMutexW(None, False, name)
        if ctypes.windll.kernel32.GetLastError() == 183: return True      # ERROR_ALREADY_EXISTS
    except Exception:
        pass
    # Запасной признак: живая копия записала свой номер и порт, и порт отвечает.
    try:
        data = json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
        pid, port = int(data.get("pid") or 0), int(data.get("port") or 0)
        if pid and pid != os.getpid() and port and _pid_alive(pid):
            with socket.create_connection(("127.0.0.1", port), timeout=1): return True
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return False


def write_instance(port):
    """Запоминает порт запущенной копии: по нему вторая копия находит её окно."""
    try: INSTANCE_FILE.write_text(json.dumps({"port": int(port), "pid": os.getpid()}), encoding="utf-8")
    except (OSError, ValueError): pass


def running_port(default):
    """Порт уже запущенной копии из этой папки. Если он не отвечает, возвращает default."""
    try: port = int(json.loads(INSTANCE_FILE.read_text(encoding="utf-8")).get("port") or 0)
    except (OSError, ValueError, TypeError, AttributeError): return default
    if port <= 0: return default
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1): return port
    except OSError:
        return default


def focus_existing_window():
    """Показывает окно уже запущенной копии из этой же папки. True, если окно нашлось."""
    if os.name != "nt": return False
    try:
        import ctypes
        from ctypes import wintypes
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        handles = []
        each = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def collect(hwnd, _):
            n = u.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value == WINDOW_TITLE: handles.append(hwnd)
            return True
        u.EnumWindows(each(collect), 0)
        for hwnd in handles:
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            h = k.OpenProcess(0x1000, False, pid.value)      # PROCESS_QUERY_LIMITED_INFORMATION
            if not h: continue
            try:
                exe = ctypes.create_unicode_buffer(1024); size = wintypes.DWORD(1024)
                ok = k.QueryFullProcessImageNameW(h, 0, exe, ctypes.byref(size))
            finally:
                k.CloseHandle(h)
            if not ok or Path(exe.value).parent.resolve() != BASE: continue
            if u.IsIconic(hwnd): u.ShowWindow(hwnd, 9)       # SW_RESTORE
            u.SetForegroundWindow(hwnd)
            u.BringWindowToTop(hwnd)
            return True
    except Exception:
        return False
    return False


def report_error(text):
    """Ошибку видно и без консоли: в файле error.log и в окне сообщения Windows."""
    try: (DATA_ROOT / "error.log").write_text(text, encoding="utf-8")
    except OSError: pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text[-1500:] + f"\n\nПодробности: {DATA_ROOT / 'error.log'}", "Панель заказов - ошибка", 0x10)
    except Exception:
        try: input("\nОШИБКА (текст выше). Нажмите Enter...")
        except Exception: pass


def main():
    global RUN_HOST, RUN_PORT
    # без консоли (--noconsole) stdout/stderr отсутствуют - уводим их в файл
    if sys.stdout is None: sys.stdout = open(DATA_ROOT / "app.log", "a", encoding="utf-8")
    if sys.stderr is None: sys.stderr = sys.stdout
    setup_logging()
    cleanup_temp_dirs()
    write_health()
    # вторую копию закрываем сразу, до базы и потоков: так её временная папка удаляется чисто
    try: want = int(cfg("PORT", "5000") or 5000)
    except ValueError: want = 5000
    if want <= 0: want = 5000
    if already_running():
        url = f"http://127.0.0.1:{running_port(want)}"
        print(f"Программа уже запущена: {url}")
        if focus_existing_window(): return              # окно уже есть - просто показываем его
        wv = None                                       # окно закрыли, а копия работает: открываем своё
        if cfg("WINDOW", "1") != "0":
            try: import webview as wv
            except ImportError: print("pywebview не установлен - открываю браузер")
        if wv is not None:
            wv.create_window(WINDOW_TITLE, url, width=1280, height=820, min_size=(900, 600))
            wv.start()
            return
        try: webbrowser.open(url)
        except Exception: pass
        return
    init_db(); cleanup_old_logs(); remote_update_check(); threading.Thread(target=auto_update_loop, daemon=True).start(); threading.Thread(target=auto_backup, daemon=True).start(); threading.Thread(target=scheduled_backup_loop, daemon=True).start(); start_archive_scheduler(); start_file_sync(); threading.Thread(target=reminder_loop, daemon=True).start(); threading.Thread(target=imap_loop, daemon=True).start(); threading.Thread(target=maintenance_loop, daemon=True).start()
    try: (DATA_ROOT / "update").mkdir(exist_ok=True)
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
    except (OSError, ValueError) as e:
        log.warning("Локальное обновление не применено: %s", e)
    host = cfg("HOST", "127.0.0.1")
    port = free_port(host, want)
    RUN_HOST, RUN_PORT = host, port
    write_instance(port)
    url = f"http://127.0.0.1:{port}"
    info = [f"Программа лежит в: {BASE}",
            f"config.txt: {'найден' if CONFIG_FILE.exists() else 'НЕ НАЙДЕН'} ({CONFIG_FILE})",
            f"Папка хранилища: {STORAGE_ROOT}"]
    if STORAGE_NOTE: info.append(STORAGE_NOTE)
    if host == "0.0.0.0": info.append("Адреса для других устройств: " + ", ".join(a["url"] for a in lan_addresses(port)))
    print("\n".join(info))
    try: (DATA_ROOT / "startup.log").write_text("\n".join(info) + "\n", encoding="utf-8")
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
    webview.create_window(WINDOW_TITLE, url, width=1280, height=820, min_size=(900, 600), js_api=JsApi())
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
