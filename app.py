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
                   url_for, send_file, abort, flash, session, get_flashed_messages, Response, make_response)
from werkzeug.security import generate_password_hash, check_password_hash
from orders_format import human, fmt_time, fmt_date, parse_money
import orders_backup
import orders_archive
import orders_reports
import orders_features
from orders_templates import PAGE, TEMPLATES_HTML, AUDIT_HTML, BACKUPS_HTML, SIMPLE_CSS, APP_CSS, APP_JS
from orders_archive import (archive_settings, log_archive, move_dir, archive_order, restore_order,
                            archive_candidates, run_auto_archive, archive_banner, archive_note)

BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent

APP_DATA = Path(os.environ.get("APPDATA") or (Path.home() / ".config")) / "OrdersPanel"
INSTALLED = (BASE / "installed.flag").is_file()   # этот файл кладёт установщик
# Одна рабочая копия: ярлык на рабочем столе и автозапуск Windows запускают exe отсюда.
INSTALL_DIR = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local")) / "Programs" / "OrdersPanel"
INSTALL_EXE = INSTALL_DIR / "OrdersPanel.exe"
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

KINDS = {"material": "материалы", "result": "готовые_работы", "portfolio": "портфолио", "source": "исходники_портфолио", "document": "документы"}



STATUSES = ["Новый", "В работе", "На проверке", "Выполнен"]
EXECUTOR_STATUSES = ["В работе", "На проверке"]
TASK_STATUSES = ["Новая", "В работу", "Выполнена", "Отменена"]
ORDER_SOURCES = ["Сайт", "Телефон", "Telegram", "WhatsApp", "Рекомендация", "Повторный клиент"]
ROLES = {"owner": "Владелец", "manager": "Менеджер", "executor": "Исполнитель", "viewer": "Наблюдатель"}
SOON_DAYS = 2
APP_VERSION = "3.33.2"
APP_STARTED = datetime.now()
SCHEMA_VERSION = 11                                    # версия схемы БД (см. MIGRATIONS)
MIGRATIONS = {
    1: "базовая схема",
    2: "3.10: документы, деньги, безопасность",
    3: "3.11: отчёты по периодам, поиск, оплата, заявки, бот",
    4: "3.14: права менеджеров, ответы клиентов, IMAP, шаблоны сообщений",
    5: "3.14: система подписки/лицензии (trial, ключи, machine binding)",
    6: "3.17.2: журнал действий владельца",
    7: "3.17.3: режим только чтения, архив диагностики",
    8: "3.23: шаблоны заказов с задачами и позициями, аудит изменений",
    9: "3.25: чек-лист готовности, теги, версии КП, CRM-карточка, сводка, шаблоны документов",
    10: "3.30: онлайн-оплата, Telegram клиента, срок ссылок, проверка целостности",
    11: "3.33: вход в кабинет по коду, сотрудники клиента, согласование КП, отзывы, документы, ссылки на работы",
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

def public_form_path(path):
    """Клиентские страницы без CSRF: вход по коду и страницы по токену в ссылке."""
    return path == "/c" or any(path.startswith(p) for p in CSRF_SAFE_PREFIX)

def csrf_field():
    t = csrf_token()
    return f'<input type="hidden" name="_csrf" value="{t}">' if t else ""

@app.before_request
def csrf_protect():
    """Меняющие данные формы без токена отклоняются."""
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"): return
    if app.config.get("TESTING"): return
    if public_form_path(request.path): return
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
    resp.headers.setdefault("Cache-Control", "no-store")
    if public_form_path(request.path): return resp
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
LICENSE_WHITELIST = ("static", "app_css", "app_js", "pwa_manifest", "pwa_sw", "pwa_icon", "login", "setup",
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
        CREATE TABLE IF NOT EXISTS order_checklist(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
            title TEXT NOT NULL, done INTEGER DEFAULT 0, sort INTEGER DEFAULT 0,
            created TEXT, done_at TEXT);
        CREATE INDEX IF NOT EXISTS idx_checklist_order ON order_checklist(order_id);
        CREATE TABLE IF NOT EXISTS quote_revisions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
            at TEXT, who TEXT, kind TEXT, discount REAL DEFAULT 0,
            items_json TEXT, base REAL DEFAULT 0, total REAL DEFAULT 0, note TEXT);
        CREATE INDEX IF NOT EXISTS idx_qrev_order ON quote_revisions(order_id);
        CREATE TABLE IF NOT EXISTS online_payments(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, provider TEXT, payment_id TEXT UNIQUE,
            amount REAL, status TEXT, created TEXT, paid_at TEXT, url TEXT, kind TEXT);
        CREATE INDEX IF NOT EXISTS idx_online_pay_order ON online_payments(order_id);
        CREATE TABLE IF NOT EXISTS client_tg_links(
            order_id INTEGER NOT NULL, client_id INTEGER, chat_id TEXT NOT NULL, created TEXT,
            PRIMARY KEY(order_id, chat_id));
        CREATE TABLE IF NOT EXISTS portal_users(
            id INTEGER PRIMARY KEY AUTOINCREMENT, client_id INTEGER NOT NULL,
            name TEXT, role TEXT, code TEXT UNIQUE, created TEXT, active INTEGER DEFAULT 1);
        CREATE INDEX IF NOT EXISTS idx_portal_users_client ON portal_users(client_id);
        CREATE TABLE IF NOT EXISTS order_feedback(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
            client_id INTEGER, rating INTEGER, text TEXT, author TEXT, created TEXT);
        CREATE INDEX IF NOT EXISTS idx_feedback_order ON order_feedback(order_id);
        CREATE TABLE IF NOT EXISTS file_shares(
            id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT UNIQUE, file_id INTEGER NOT NULL,
            order_id INTEGER NOT NULL, client_id INTEGER, created TEXT, expires_at TEXT, revoked INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS idx_file_shares_file ON file_shares(file_id);
        """)
        try:
            c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS orders_fts USING fts5(title, body, tokenize='unicode61')")
        except sqlite3.Error:
            pass                                        # в редких сборках SQLite нет FTS5 — поиск работает через LIKE
        cols = [r[1] for r in c.execute("PRAGMA table_info(orders)")]
        if "assignee_id" not in cols:                      # обновление со старой версии
            c.execute("ALTER TABLE orders ADD COLUMN assignee_id INTEGER")
        for col in ("telegram", "whatsapp", "address", "birthday", "next_contact"):   # контакты и CRM
            if col not in [r[1] for r in c.execute("PRAGMA table_info(clients)")]:
                c.execute(f"ALTER TABLE clients ADD COLUMN {col} TEXT")
        if "client_id" not in cols:
            c.execute("ALTER TABLE orders ADD COLUMN client_id INTEGER")
        if "share_token" not in cols:
            c.execute("ALTER TABLE orders ADD COLUMN share_token TEXT")
        if "tags" not in cols:
            c.execute("ALTER TABLE orders ADD COLUMN tags TEXT DEFAULT ''")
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
        if "portal_token_at" not in [r[1] for r in c.execute("PRAGMA table_info(clients)")]:
            c.execute("ALTER TABLE clients ADD COLUMN portal_token_at TEXT")
        if "portal_code" not in [r[1] for r in c.execute("PRAGMA table_info(clients)")]:
            c.execute("ALTER TABLE clients ADD COLUMN portal_code TEXT")
        for col, typ in (("quote_client_status", "TEXT"), ("quote_client_total", "REAL"),
                         ("quote_client_at", "TEXT"), ("quote_client_note", "TEXT")):
            if col not in [r[1] for r in c.execute("PRAGMA table_info(orders)")]:
                c.execute(f"ALTER TABLE orders ADD COLUMN {col} {typ}")
        c.execute("UPDATE clients SET portal_token_at=? WHERE portal_token IS NOT NULL AND portal_token<>'' "
                  "AND (portal_token_at IS NULL OR portal_token_at='')", (iso_now(),))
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

def make_backup(tag="auto"):
    return orders_backup.make_backup(tag, DB_PATH, KEY_PATH, SETTINGS, BACKUP_DIR, offsite_copy)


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
    target = update_target().resolve()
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
    if request.endpoint in ("static", "app_css", "app_js", "pwa_manifest", "pwa_sw", "pwa_icon", "pwa_offline"): return
    if (request.path == "/c" or request.path.startswith("/s/") or request.path.startswith("/r/")
            or request.path.startswith("/brief") or request.path.startswith("/c/")
            or request.path.startswith("/intake/") or request.path.startswith("/pay/")): return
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
       and not (request.path == "/c" or request.path.startswith("/s/") or request.path.startswith("/r/")
                or request.path.startswith("/brief") or request.path.startswith("/c/")
                or request.path.startswith("/intake/") or request.path.startswith("/pay/")):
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
    if request.endpoint in ("owner_readonly", "login", "logout", "activate", "client_portal_login"):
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
    url = public_base() + url_for("client_view", token=tok)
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
    files = db().execute("SELECT * FROM files WHERE order_id=? AND kind='result' ORDER BY id DESC", (o["id"],)).fetchall()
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
    """Файл заказа для клиентской ссылки: только готовые работы, без проверки роли и без get_order."""
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=?", (fid, o["id"])).fetchone() or abort(404)
    if r["kind"] != "result": abort(404)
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
            "links_page": "Публичные ссылки", "integrity_page": "Целостность файлов",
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
    elif ep in SETTINGS_SUB:
        name, parent = SETTINGS_SUB[ep], ("Настройки", url_for("settings_page"))
    elif ep in UPDATE_SUB:
        name, parent = UPDATE_SUB[ep], ("Обновление", url_for("update_page"))
    elif ep in OWNER_SUB:
        name, parent = OWNER_SUB[ep], ("Владелец", url_for("owner_page"))
    else: name = SECTIONS.get(ep)
    return {"section": name, "section_parent": parent}

SETTINGS_SUB = {"settings_general_page": "Общие настройки", "settings_notifications_page": "Уведомления",
                "settings_messages": "Шаблоны сообщений", "settings_docs_page": "Реквизиты и шаблоны документов",
                "settings_intake_page": "Приём заявок", "settings_license_page": "Лицензии",
                "settings_phone_page": "Приложение на телефон"}
UPDATE_SUB = {"update_build_page": "Сборка обновления"}
OWNER_SUB = {"owner_keyfile": "Ключи", "owner_keygen": "Ключи", "owner_readonly": "Ключи", "owner_verify": "Ключи"}
NAV_ALIASES = {
    "order": "index", "quote_page": "index", "compare_versions": "index",
    "client": "clients", "settings_general_page": "settings_page",
    "settings_notifications_page": "settings_page", "settings_messages": "settings_page",
    "settings_docs_page": "settings_page", "settings_intake_page": "settings_page",
    "settings_license_page": "settings_page", "owner_keyfile": "owner_page",
    "owner_keygen": "owner_page", "owner_readonly": "owner_page", "owner_verify": "owner_page",
    "update_build_page": "update_page", "update_check": "update_page", "update_install": "update_page",
    "update_local": "update_page", "update_upload": "update_page",
    "order_archive": "archive_page", "order_restore": "archive_page", "trash_restore": "trash_page",
}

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
    """Счётчик срочных и просроченных задач для меню."""
    u = getattr(g, "user", None)
    if not u: return {"tasks_open": 0}
    today = date.today().isoformat()
    base = "status NOT IN ('Выполнена','Отменена') AND due IS NOT NULL AND due<>'' AND due<=?"
    if can_view_all():
        n = db().execute(f"SELECT COUNT(*) FROM tasks WHERE {base}", (today,)).fetchone()[0]
    else:
        n = db().execute(f"SELECT COUNT(*) FROM tasks WHERE (assignee_id=? OR created_by=?) AND {base}",
                         (u["id"], u["id"], today)).fetchone()[0]
    return {"tasks_open": n}

@app.context_processor
def inject_nav():
    """Подсветка активного раздела и счётчики для меню."""
    u = getattr(g, "user", None)
    if not u:
        return {"nav_key": "", "nav_overdue": 0, "nav_debt": 0.0, "nav_debt_text": "", "nav_debtors": 0,
                "nav_backup_warn": False, "nav_backup_at": ""}
    ep = request.endpoint or ""
    key = NAV_ALIASES.get(ep, ep)
    if ep == "clients" and request.args.get("regular"):
        key = "clients_regular"
    today = date.today().isoformat()
    if can_view_all():
        nav_overdue = db().execute("SELECT COUNT(*) FROM orders WHERE archived=0 AND status<>'Выполнен' "
                                   "AND deadline IS NOT NULL AND deadline<>'' AND deadline<?", (today,)).fetchone()[0]
    else:
        nav_overdue = db().execute("SELECT COUNT(*) FROM orders WHERE archived=0 AND assignee_id=? AND status<>'Выполнен' "
                                   "AND deadline IS NOT NULL AND deadline<>'' AND deadline<?", (u["id"], today)).fetchone()[0]
    debt, debtors = 0.0, 0
    if u["role"] in ("manager", "owner") and has_perm("money"):
        for r in db().execute("SELECT o.amount, COALESCE(SUM(p.amount),0) paid FROM orders o "
                              "LEFT JOIN payments p ON p.order_id=o.id WHERE o.archived=0 GROUP BY o.id").fetchall():
            d = float(r["amount"] or 0) - float(r["paid"] or 0)
            if d > 0.004:
                debt += d; debtors += 1
    bak = last_backup()
    backup_warn, backup_at = False, ""
    if bak:
        backup_at = bak["at"]
        try: backup_warn = (datetime.now() - datetime.strptime(bak["at"], "%d.%m.%Y %H:%M")).days >= 2
        except ValueError: pass
    else:
        backup_warn = True
    return {"nav_key": key, "nav_overdue": nav_overdue, "nav_debt": round(debt, 2),
            "nav_debt_text": money(debt) if debt > 0 else "", "nav_debtors": debtors,
            "nav_backup_warn": backup_warn, "nav_backup_at": backup_at}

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

@app.route("/static/app.css")
def app_css():
    from flask import Response
    r = Response(APP_CSS, mimetype="text/css")
    r.headers["Cache-Control"] = "public, max-age=31536000, immutable" if request.args.get("v") else "no-cache"
    return r

@app.route("/static/app.js")
def app_js():
    from flask import Response
    r = Response(APP_JS, mimetype="application/javascript")
    r.headers["Cache-Control"] = "public, max-age=31536000, immutable" if request.args.get("v") else "no-cache"
    return r

@app.route("/manifest.webmanifest")
def pwa_manifest():
    from flask import jsonify
    return jsonify({
        "id": "/", "name": "Панель заказов", "short_name": "Заказы",
        "description": "Заказы, клиенты, задачи и файлы студии", "lang": "ru",
        "start_url": "/", "scope": "/",
        "display": "standalone", "display_override": ["standalone"],
        "background_color": "#232629", "theme_color": "#2fa8ff",
        "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}],
        "shortcuts": [{"name": "Заказы", "url": "/"},
                      {"name": "Задачи", "url": "/tasks"},
                      {"name": "Новый заказ", "url": "/?new=1"}],
    })

@app.route("/icon-<int:size>.png")
def pwa_icon(size):
    if size not in (192, 512): abort(404)
    from flask import Response
    return Response(_pwa_icon(size), mimetype="image/png")

@app.route("/offline")
def pwa_offline():
    return simple_page("Нет сети", "<p>Программа не может связаться с компьютером. Проверьте, что панель запущена и связь восстановилась. Страница сама обновится, когда связь появится.</p><p><a href='/'>Попробовать снова</a></p><script>setTimeout(function(){location.replace('/')},5000)</script>")

@app.route("/sw.js")
def pwa_sw():
    from flask import Response
    js = """const CACHE='orders-v7';
self.addEventListener('install',function(e){e.waitUntil(caches.open(CACHE).then(function(c){return c.addAll(['/offline','/manifest.webmanifest','/icon-192.png','/icon-512.png']);}));self.skipWaiting();});
self.addEventListener('activate',function(e){e.waitUntil(caches.keys().then(function(ks){return Promise.all(ks.filter(function(k){return k!==CACHE;}).map(function(k){return caches.delete(k);}));}));self.clients.claim();});
function retry(u,t){return fetch(u).catch(function(){return new Promise(function(ok){setTimeout(ok,t);}).then(function(){return fetch(u);});});}
self.addEventListener('fetch',function(e){var r=e.request;if(r.method!=='GET')return;
if(r.mode==='navigate'){e.respondWith(retry(r,1200).catch(function(){return retry(r,2500);}).then(function(res){if(res&&res.ok&&r.url.indexOf(self.location.origin)===0){var c=res.clone();caches.open(CACHE).then(function(ca){ca.put(r,c);});}return res;}).catch(function(){return caches.match(r).then(function(hit){return hit||caches.match('/offline');});}));return;}  // онлайн всегда свежая страница; без сети показываем последнюю открытую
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

def update_target():
    """Куда ставить обновление: в установленную копию (Local\\Programs\\OrdersPanel), если она есть."""
    if FROZEN and INSTALLED and INSTALL_EXE.is_file(): return INSTALL_EXE
    return SELF

def hand_over_to_installed():
    """Любая копия, кроме установленной (Local\\Programs\\OrdersPanel), открывает установленную
    программу и закрывается: старая или перенесённая копия больше не работает.
    Без установленной копии (переносной режим на другом компьютере) работает как раньше."""
    if not FROZEN or not INSTALL_EXE.is_file(): return False
    try:
        if os.path.normcase(str(SELF)) == os.path.normcase(str(INSTALL_EXE.resolve())): return False
        subprocess.Popen([str(INSTALL_EXE)], cwd=str(INSTALL_DIR), creationflags=0x00000008)
    except OSError:
        return False
    return True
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
    update_extra_files(m)                     # проверяем имена модулей ещё до скачивания
    v = str(m.get("version", "0") or "0")
    ch = str(m.get("channel") or "stable").strip().lower()
    if ch not in ("stable", "beta"): ch = "stable"
    newer = vtuple(v) > vtuple(APP_VERSION)
    blocked = newer and ch == "beta" and update_channel() != "beta"
    return {"loc": loc, "m": m, "version": v, "newer": newer and not blocked,
            "notes": m.get("notes", ""), "channel": ch, "blocked_channel": blocked}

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

def update_channel():
    """Канал обновлений: stable (по умолчанию) или beta."""
    ch = str(cfg("UPDATE_CHANNEL", "stable") or "stable").strip().lower()
    return "beta" if ch == "beta" else "stable"

LAST_UPDATE_FILE = DATA_ROOT / "last_update.json"

def save_update_notes(meta):
    """Запоминает, что нового в установленной версии, для меню «Обновление»."""
    try:
        LAST_UPDATE_FILE.write_text(json.dumps({"version": str(meta.get("version") or APP_VERSION),
            "notes": str(meta.get("notes") or ""), "at": iso_now()}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass

def last_update_info():
    try:
        d = json.loads(LAST_UPDATE_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None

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
    if Path(p).resolve() != runner.resolve():     # скачанный установщик уже лежит под этим именем
        runner.unlink(missing_ok=True)
        shutil.move(str(p), runner)
    WATCHDOG.write_text(WATCHDOG_PS1, encoding="utf-8-sig")
    try: HEALTH.unlink(missing_ok=True)
    except OSError: pass
    args = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
            "/CLOSEAPPLICATIONS", '/MERGETASKS="!autostart,!desktopicon"',
            f'/DIR="{INSTALL_DIR}"',
            f'/LOG="{DATA_ROOT / "install.log"}"']
    watch = (f'powershell -NoProfile -ExecutionPolicy Bypass -File "{WATCHDOG}" '
             f'-Target "{update_target()}" -Old "{old_exe}" -Health "{HEALTH}" -Version "{new_version}"')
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
    save_update_notes(meta or {})
    bk = DATA_ROOT / "backup"; bk.mkdir(exist_ok=True)       # копия текущей версии на случай отката
    old_exe = bk / f"{SELF.stem}_v{APP_VERSION}_{datetime.now():%Y%m%d_%H%M%S}{SELF.suffix}"
    shutil.copy2(SELF, old_exe)
    if FROZEN and key == "setup":                       # установленная копия: тихий установщик
        _prepare_setup_update(p, old_exe, str(meta.get("version") or "")); PENDING_SETUP = True
    elif FROZEN:                                        # exe нельзя заменить на ходу: меняет скрипт после выхода
        target = update_target()
        new = target.with_name("OrdersPanel.new.exe"); new.unlink(missing_ok=True); shutil.move(str(p), new)
        UPDATE_BAT.write_text("@echo off\r\nchcp 65001 >nul\r\nset \"_MEIPASS2=\"\r\nset \"_PYI_APPLICATION_HOME_DIR=\"\r\nset \"_PYI_ARCHIVE_FILE=\"\r\nset \"_PYI_PARENT_PROCESS_LEVEL=\"\r\nset \"_PYI_SPLASH_IPC=\"\r\nset PYINSTALLER_RESET_ENVIRONMENT=1\r\nset n=0\r\n:w\r\nset /a n+=1\r\nif %n% gtr 90 exit /b 1\r\n"
            f'timeout /t 1 >nul\r\nmove /Y "{new}" "{target}" >nul 2>&1\r\nif errorlevel 1 goto w\r\n'
            f'start "" "{target}"\r\ndel "%~f0"\r\n', encoding="utf-8")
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
        try: stop_tunnel()
        except Exception: pass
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

def preflight_update(p, meta=None):
    """Проверка обновления на копии базы: рабочие данные не трогаются. -> (ok, сообщение)."""
    import tempfile
    try:
        check_update_file(p, meta)
        with tempfile.TemporaryDirectory(prefix="op_preflight_") as td:
            tdp = Path(td)
            dbcopy = tdp / "orders.db"
            if DB_PATH.exists():
                orders_backup._db_snapshot(DB_PATH, dbcopy)
            con = sqlite3.connect(dbcopy) if dbcopy.exists() else None
            n = 0
            if con is not None:
                try:
                    if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        return False, "копия базы не прошла проверку целостности"
                    n = con.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
                except sqlite3.Error:
                    n = 0
                finally:
                    con.close()
            if p.suffix.lower() == ".py":
                verify_source(p)
                script = tdp / "app_new.py"
                shutil.copy2(p, script)
                code = ("import importlib.util; spec=importlib.util.spec_from_file_location('app_new', r'%s'); "
                        "m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m); m.init_db(); "
                        "print('ok', m.APP_VERSION)" % str(script))
                env = {k: v for k, v in os.environ.items() if k not in ("_MEIPASS2",)}
                env.update({"STORAGE_ROOT": str(tdp), "LICENSE_DISABLED": "1", "PYTHONIOENCODING": "utf-8"})
                r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=180,
                                   encoding="utf-8", errors="replace", env=env)
                if r.returncode != 0 or "ok " not in (r.stdout or ""):
                    err = ((r.stderr or r.stdout or "") or "").strip().splitlines()
                    return False, "Новая версия не прошла проверку на копии базы: " + (err[-1] if err else "неизвестная ошибка")
                return True, (f"Проверка на копии базы пройдена: заказов в копии — {n}, "
                              f"новая версия запускается, рабочие данные не затронуты")
            verify_update(p)
            return True, f"Подпись проверена, копия базы целая (заказов — {n}). Рабочие данные не затронуты"
    except Exception as e:
        return False, f"Проверка не пройдена: {e}"

@app.route("/update/preflight", methods=["POST"])
@manager_only
def update_preflight():
    f = find_update_file()
    if not f: flash("Файл обновления в папке программы не найден"); return redirect(url_for("update_page"))
    ok, msg = preflight_update(f["path"])
    audit("update_preflight", "system", 0, note=msg[:300])
    flash(msg)
    return redirect(url_for("update_page"))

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
                  found=safe_find(), base_dir=BASE, channel=update_channel(),
                  last_info=last_update_info(),
                  auto=cfg("AUTO_UPDATE", "0") == "1", installed=INSTALLED, **kw)

@app.route("/update/channel", methods=["POST"])
@manager_only
def update_channel_set():
    ch = request.form.get("channel", "stable")
    ch = "beta" if ch == "beta" else "stable"
    st = load_settings(); st["UPDATE_CHANNEL"] = ch; save_settings(st)
    if ch == "stable":
        with UPDATE_LOCK:
            info = UPDATE_CHECK.get("info")
            if info and info.get("channel") == "beta": UPDATE_CHECK["info"] = None
    flash("Канал обновлений: " + ("бета (новые версии раньше остальных)" if ch == "beta" else "стабильный"))
    return redirect(url_for("update_page"))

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

def integrity_check(fix=False):
    """Проверка целостности хранилища: база, папки заказов, файлы, последний снимок.
    fix=True безопасно исправляет: создаёт папки, убирает записи о пропавших файлах,
    регистрирует файлы без записи, делает новый снимок при проблеме. -> отчёт-словарь."""
    issues, fixed = [], []
    res = {"ok": True, "issues": issues, "fixed": fixed, "checked": 0, "at": iso_now()}
    try:
        qc = db().execute("PRAGMA quick_check(1)").fetchone()[0]
    except sqlite3.Error as e:
        qc = f"ошибка: {e}"
    if qc != "ok":
        issues.append(f"База данных повреждена: {qc}")
    rows_orders = db().execute("SELECT * FROM orders").fetchall()
    for o in rows_orders:
        res["checked"] += 1
        base = order_base(o)
        if not base.exists():
            msg = f"Заказ №{o['id']} «{o['title']}»: нет папки заказа"
            if fix and not o["archived"]:
                try:
                    base.mkdir(parents=True, exist_ok=True); fixed.append(msg + " — папка создана")
                except OSError as e:
                    issues.append(msg + f" (не удалось создать: {e})")
            else:
                issues.append(msg)
            continue
        known = set()
        for r in db().execute("SELECT id, kind, name FROM files WHERE order_id=?", (o["id"],)).fetchall():
            if r["kind"] not in KINDS: continue
            known.add((r["kind"], r["name"]))
            if not (base / KINDS[r["kind"]] / r["name"]).is_file():
                msg = f"Заказ №{o['id']}: в базе есть файл «{r['name']}», а на диске его нет"
                if fix:
                    db().execute("DELETE FROM file_versions WHERE file_id=?", (r["id"],))
                    db().execute("DELETE FROM files WHERE id=?", (r["id"],))
                    fixed.append(msg + " — запись удалена из базы")
                else:
                    issues.append(msg)
        for kind, sub in KINDS.items():
            d = base / sub
            if not d.is_dir(): continue
            try: entries = [p for p in d.iterdir() if p.is_file() and not p.name.startswith(".")]
            except OSError: continue
            for p in entries:
                if (kind, p.name) in known: continue
                msg = f"Заказ №{o['id']}: файл «{p.name}» в папке «{sub}» не записан в базе"
                if fix:
                    try:
                        db().execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                                     (o["id"], kind, p.name, p.stat().st_size, now()))
                        fixed.append(msg + " — запись добавлена")
                    except (sqlite3.Error, OSError) as e:
                        issues.append(msg + f" (не удалось: {e})")
                else:
                    issues.append(msg)
    if fix:
        try: db().commit()
        except sqlite3.Error: pass
    try: zips = sorted(BACKUP_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError: zips = []
    if not zips:
        msg = "Нет ни одного резервного снимка"
        if fix:
            snap = make_backup("nightly")
            if snap: fixed.append(msg + f" — создан снимок {snap.name}")
            else: issues.append(msg + " (создать не удалось)")
        else:
            issues.append(msg)
    else:
        ok_b, why = orders_backup.verify_backup(zips[0])
        if not ok_b:
            msg = f"Последний снимок {zips[0].name} не прошёл проверку: {why}"
            if fix:
                snap = make_backup("repair")
                if snap: fixed.append(msg + f" — создан новый снимок {snap.name}")
                else: issues.append(msg + " (новый снимок создать не удалось)")
            else:
                issues.append(msg)
    res["ok"] = not issues
    try: kv_set("integrity_report", json.dumps(res, ensure_ascii=False))
    except Exception: pass
    return res

def integrity_notify(res):
    """Уведомить руководителей о проблемах или исправлениях после ночной проверки."""
    if res["ok"] and not res["fixed"]: return
    title = ("Проверка хранилища: найдены проблемы" if not res["ok"] else
             "Проверка хранилища: проблемы исправлены")
    body = "; ".join((res["issues"] + res["fixed"])[:5])[:500]
    try:
        for u in db().execute("SELECT id FROM users WHERE role IN ('manager','owner')").fetchall():
            db().execute("DELETE FROM notifications WHERE user_id=? AND kind='integrity'", (u["id"],))
            db().execute("INSERT INTO notifications(user_id,kind,entity,entity_id,title,body,link,created,read) VALUES(?,?,?,?,?,?,?,?,0)",
                         (u["id"], "integrity", "system", 0, title, body, "/integrity", iso_now()))
        db().commit()
    except sqlite3.Error as e:
        log.warning("Не удалось записать уведомление о целостности: %s", e)

@app.route("/integrity", methods=["GET", "POST"])
@manager_only
def integrity_page():
    if request.method == "POST":
        fix = request.form.get("action") == "fix"
        res = integrity_check(fix=fix)
        audit("integrity", "system", 0, note=("исправление" if fix else "проверка")
              + f": проблем {len(res['issues'])}, исправлено {len(res['fixed'])}")
        if res["ok"] and not res["fixed"]: flash("Проверка пройдена: всё в порядке")
        elif res["ok"]: flash(f"Исправлено: {len(res['fixed'])}")
        else: flash(f"Найдено проблем: {len(res['issues'])}")
        return redirect(url_for("integrity_page"))
    rep = None
    raw = kv_get("integrity_report", "")
    if raw:
        try: rep = json.loads(raw)
        except ValueError: rep = None
    e = _html.escape
    b = ("<p class='mute'>Проверяет базу данных, папки заказов, записи о файлах и последний резервный снимок. "
         "Ночью проверка запускается сама и исправляет то, что можно исправить безопасно.</p>"
         "<form method='post' style='display:flex;gap:8px;flex-wrap:wrap'>"
         "<button name='action' value='check' class='ghost' style='color:var(--ink);margin:0'>Проверить</button>"
         "<button name='action' value='fix'>Проверить и исправить</button></form>")
    if rep:
        b += (f"<p class='mute' style='margin-top:12px'>Последняя проверка: {e(str(rep.get('at', '')))} · "
              f"проверено заказов: {rep.get('checked', 0)}</p>")
        if rep.get("issues"):
            b += "<h2>Проблемы</h2><ul>" + "".join(f"<li>{e(x)}</li>" for x in rep["issues"]) + "</ul>"
        else:
            b += "<div class='alert soon' style='margin-top:12px'>Проблем не найдено.</div>"
        if rep.get("fixed"):
            b += "<h2>Исправлено</h2><ul>" + "".join(f"<li>{e(x)}</li>" for x in rep["fixed"]) + "</ul>"
    else:
        b += "<p class='empty' style='margin-top:12px'>Проверка ещё не запускалась.</p>"
    return render("integrity", integrity_html=b)

def _repeat_snooze():
    try:
        data = json.loads(kv_get("repeat_snooze", "{}"))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}

def repeat_reminders():
    """Клиенты, у которых давно был выполнен заказ и нет нового: повод напомнить о повторном заказе."""
    try: days = max(7, int(cfg("REPEAT_ORDER_DAYS", "60") or 60))
    except (TypeError, ValueError): days = 60
    today = date.today()
    snooze = _repeat_snooze()
    rows = db().execute(
        "SELECT o.id, o.client_id, o.title, o.completed_at, o.created_iso, "
        "COALESCE(c.name, NULLIF(o.client,''), 'Без клиента') cname, c.phone, c.email "
        "FROM orders o LEFT JOIN clients c ON c.id=o.client_id "
        "WHERE o.archived=0 AND o.status='Выполнен' AND o.client_id IS NOT NULL "
        "ORDER BY COALESCE(o.completed_at, o.created_iso) DESC").fetchall()
    out, seen = [], set()
    for r in rows:
        cid = r["client_id"]
        if cid in seen: continue
        seen.add(cid)                      # самый свежий выполненный заказ клиента
        if db().execute("SELECT 1 FROM orders WHERE client_id=? AND archived=0 AND status<>'Выполнен' LIMIT 1", (cid,)).fetchone():
            continue                       # есть заказ в работе — напоминать не нужно
        base = (r["completed_at"] or r["created_iso"] or "")[:10]
        try: d = date.fromisoformat(base)
        except ValueError: continue
        ago = (today - d).days
        if ago < days or ago > 730: continue
        until = snooze.get(str(r["id"]))
        if until and until >= today.isoformat(): continue
        out.append({"order_id": r["id"], "client_id": cid, "client": r["cname"], "title": r["title"],
                    "done": d.isoformat(), "days": ago, "phone": r["phone"] or "", "email": r["email"] or ""})
    out.sort(key=lambda x: x["days"], reverse=True)
    return out[:20]

@app.route("/repeat/<int:oid>/snooze", methods=["POST"])
@manager_only
def repeat_snooze(oid):
    get_order(oid)
    try: days = max(7, int(cfg("REPEAT_SNOOZE_DAYS", "60") or 60))
    except (TypeError, ValueError): days = 60
    sn = _repeat_snooze()
    sn[str(oid)] = (date.today() + timedelta(days=days)).isoformat()
    kv_set("repeat_snooze", json.dumps(sn, ensure_ascii=False))
    flash(f"Напоминание скрыто. Вернётся через {days} дн.")
    return redirect(url_for("today_page"))

def maintenance_loop():
    """Раз в сутки чистит старые журналы, сжимает базу и проверяет целостность хранилища."""
    while True:
        time.sleep(24 * 3600)
        try:
            with app.app_context():
                cleanup_old_logs()
                maybe_vacuum()
                res = integrity_check(fix=True)
                integrity_notify(res)
                if res["issues"] or res["fixed"]:
                    log.info("Ночная проверка хранилища: проблем %d, исправлено %d",
                             len(res["issues"]), len(res["fixed"]))
        except Exception as e:
            log.warning("Ночная проверка хранилища не выполнена: %s", e)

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


def actor(): return g.user["full_name"] if getattr(g, "user", None) else "автоматически"







def start_archive_scheduler():
    def loop():
        time.sleep(30)
        while True:
            try:
                with app.app_context(): run_auto_archive()
            except Exception as e: log.warning("Ошибка автоархивации: %s", e)
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True).start()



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
# Готовые форматы для пакетной сборки портфолио: ключ -> (подпись, ширина, высота)
AGENT_FORMATS = {"sample": ("Как образец", 0, 0), "square": ("Квадрат 1:1", 1080, 1080),
                 "story": ("Сторис 9:16", 1080, 1920), "cover": ("Обложка 16:9", 1280, 720),
                 "a4": ("Лист A4", 2480, 3508)}

def agent_key(): return os.environ.get("ANTHROPIC_API_KEY") or load_settings().get("ANTHROPIC_API_KEY", "")
def mask_key(k): return "•" * 8 + k[-4:] if len(k) > 8 else "•" * len(k)

def agent_cfg():
    return {"model": kv_get("agent_model", AGENT_MODELS[0]), "brand": kv_get("agent_brand", ""), "brief": kv_get("agent_brief", ""),
            "brand_colors": kv_get("agent_colors", ""), "brand_font": kv_get("agent_font", ""),
            "brand_rules": kv_get("agent_rules", ""),
            "max_pages": int(kv_get("agent_max_pages", "3")), "max_images": int(kv_get("agent_max_images", "10")),
            "long_side": int(kv_get("agent_long_side", "2000")),
            "limit_month": int(kv_get("agent_limit_month", "0") or 0)}

def normalize_colors(raw):
    """Список фирменных цветов: #rrggbb через запятую или пробел. Некорректные значения отбрасываются."""
    out = []
    for c in re.split(r"[\s,;]+", str(raw or "")):
        c = c.strip()
        if re.fullmatch(r"#?[0-9a-fA-F]{6}", c):
            c = "#" + c.lstrip("#").lower()
            if c not in out: out.append(c)
    return ",".join(out[:8])

def agent_brand_prompt(cf):
    """Правила фирменного стиля студии для задания агенту."""
    lines = []
    if cf["brand_colors"]:
        lines.append("ФИРМЕННЫЕ ЦВЕТА СТУДИИ (используй именно их для фона, акцентов и текста): " + cf["brand_colors"])
    if cf["brand_font"]:
        lines.append("ФИРМЕННЫЙ ШРИФТ: " + ("антиква (serif)" if cf["brand_font"] == "serif" else "гротеск (sans)"))
    if cf["brand_rules"]:
        lines.append("ФИРМЕННЫЕ ПРАВИЛА (обязательны, важнее стиля образца):\n" + cf["brand_rules"])
    return "\n".join(lines)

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
        fmts = [f for f in (opts.get("formats") or ["sample"]) if f in AGENT_FORMATS] or ["sample"]
        base_content = None
        out_dir, logs, ids, sets = kind_dir(o, "portfolio"), [], [], []
        total_in, total_out, comments = 0, 0, []
        imgs = {}
        for n, (label, p) in enumerate(items, 1):
            im = load_img(p); imgs[f"img{n}"] = im
        brand_block = agent_brand_prompt(cf)
        for fmt in fmts:
            flabel, fw, fh = AGENT_FORMATS[fmt]
            if fmt == "sample" or not fw or not fh:
                W, H = canvas_size(sample, cf["long_side"]); flabel = "формат образца" if sample is not None else "стандартный"
            else:
                k = cf["long_side"] / max(fw, fh); W, H = max(200, int(fw * k)), max(200, int(fh * k))
            head = [f"Заказ №{o['id']}: {o['title']}", f"Клиент: {o['client'] or 'не указан'}", f"Статус: {o['status']}",
                    f"Описание и требования заказа:\n{o['description'] or '(не заполнено)'}",
                    f"Формат: {flabel}. Размер страницы: {W}x{H}px (пропорции {W / H:.3f}). Чтобы элемент был квадратным, h = w * {W / H:.3f}. "
                    f"Размер шрифта size — доля высоты страницы (0.02 мелкий текст, 0.05 заголовок). Максимум страниц: {cf['max_pages']}."]
            if cf["brand"]: head.append(f"Подпись/студия, которую нужно указать в портфолио: {cf['brand']}")
            if cf["brief"]: head.append(f"Общие указания студии:\n{cf['brief']}")
            if brand_block: head.append(brand_block)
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
            for n, (label, p) in enumerate(items, 1):
                im = imgs[f"img{n}"]
                content += [{"type": "text", "text": f"img{n} — {label}, файл «{p.name}», {im.width}x{im.height}px (пропорции {im.width / im.height:.2f})"}, img_block(im)]
            for name, t in texts: content.append({"type": "text", "text": f"Текстовый материал «{name}»:\n{t}"})
            step(f"Агент проектирует макет: {flabel}..." if len(fmts) > 1 else "Агент изучает материалы и проектирует макет...")
            spec, use = claude_call(BUILD_SYSTEM, content, BUILD_TOOL, 8000)
            total_in += use[0]; total_out += use[1]
            if not spec.get("pages"): raise RuntimeError("агент не вернул ни одной страницы")
            step("Рисую страницы...")
            prefix = "Портфолио" if fmt == "sample" else f"Портфолио_{fmt}"
            for i, page in enumerate(spec["pages"][:cf["max_pages"]], 1):
                path = unique_path(out_dir, f"{prefix}_{clean(o['title'], 30)}_{i}.jpg")
                render_page(page, imgs, W, H, logs.append).save(path, "JPEG", quality=93, optimize=True)
                cur = db().execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                                   (o["id"], "portfolio", path.name, path.stat().st_size, now())); ids.append(cur.lastrowid)
            db().commit()
            comments.append(((flabel + ": ") if len(fmts) > 1 else "") + (spec.get("comment") or ""))
            sets.append({"format": fmt, "label": flabel, "size": [W, H], "spec": spec})
        touch(o["id"])
        comment = " ".join(x for x in comments if x) + (f" ({'; '.join(logs)})" if logs else "")
        db().execute("UPDATE agent_runs SET status='done', step='Готово', spec=?, outputs=?, comment=?, tokens_in=?, tokens_out=? WHERE id=?",
                     (json.dumps({"sets": sets} if len(sets) > 1 else (sets[0]["spec"] if sets else {}), ensure_ascii=False),
                      json.dumps(ids), comment, total_in, total_out, run_id))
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
    formats = [x for x in f.getlist("formats") if x in AGENT_FORMATS] or ["sample"]
    try: start_run(o, sid, f.get("note", "").strip(), {"use_results": bool(f.get("use_results")),
                   "use_materials": bool(f.get("use_materials")), "formats": formats})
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
    return render("agent", ag=agent_cfg(), formats=AGENT_FORMATS, key_mask=mask_key(key) if key else "", key_env=bool(os.environ.get("ANTHROPIC_API_KEY")),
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
    kv_set("agent_colors", normalize_colors(f.get("brand_colors", "")))
    kv_set("agent_font", f.get("brand_font", "").strip() if f.get("brand_font") in ("sans", "serif") else "")
    kv_set("agent_rules", f.get("brand_rules", "").strip()[:2000])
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
KIND_LABELS = {"material": "Материалы заказа", "result": "Выполненные работы", "portfolio": "Портфолио", "source": "Исходники для портфолио", "document": "Документы для клиента"}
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
    if kind == "document" and not is_mgr(): return False
    if kind == "result" and o["status"] == "Выполнен" and not is_mgr(): return False
    return True

def can_delete_file(o, f):
    if o["archived"]: return False
    if is_mgr(): return True
    if f["kind"] in ("material", "document"): return False
    return not (f["kind"] == "result" and o["status"] == "Выполнен")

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
              "COMPANY_BANK", "COMPANY_SIGN", "QUOTE_TERMS", "SESSION_HOURS",
              "DOC_TPL_CONTRACT", "DOC_TPL_ACT", "DOC_TPL_INVOICE"):
        if k not in request.form: continue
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
    st = load_settings()
    info = network_info()
    bak = last_backup()
    tg = bool((st.get("TELEGRAM_BOT_TOKEN") or cfg("TELEGRAM_BOT_TOKEN", "")) and
              (st.get("TELEGRAM_CHAT_ID") or cfg("TELEGRAM_CHAT_ID", "")))
    mail = bool(st.get("SMTP_HOST") or cfg("SMTP_HOST", ""))
    docs_ok = bool((st.get("COMPANY_NAME") or cfg("COMPANY_NAME", "")).strip())
    ss = {
        "general": {"text": f"Порт {info['port']} · сеть {'включена' if info['lan'] else 'выключена'}", "ok": info["lan"]},
        "notifications": {"text": "Telegram настроен" if tg else ("Почта настроена" if mail else "Telegram и почта не настроены"), "ok": tg or mail},
        "messages": {"text": "Шаблоны сохранены" if (st.get("QUOTE_TERMS") or "").strip() else "Стандартные тексты", "ok": True},
        "docs": {"text": "Реквизиты заполнены" if docs_ok else "Реквизиты не заполнены", "ok": docs_ok},
        "intake": {"text": "Telegram-бот подключён" if tg else "Вебхук без бота", "ok": tg},
        "backup": {"text": (f"Последний снимок: {bak['at']}" if bak else "Снимков пока нет"), "ok": bool(bak)},
    }
    return render("settings", st=st, ss=ss)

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
                  intake_url=public_base() + url_for("intake_webhook", token=intake_token()),
                  yk_webhook=public_base() + url_for("yk_callback"))

@app.route("/settings/docs", methods=["GET"])
@manager_only
def settings_docs_page():
    return render("settings_docs", st=load_settings(), yk_webhook=public_base() + url_for("yk_callback"))

@app.route("/settings/intake")
@manager_only
def settings_intake_page():
    return render("settings_intake", intake_url=public_base() + url_for("intake_webhook", token=intake_token()))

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

@app.route("/backups/download/<path:name>")
@manager_only
def backups_download(name):
    if "/" in name or "\\" in name or not name.endswith(".zip"): abort(404)
    p = BACKUP_DIR / name
    if not p.is_file() or p.parent != BACKUP_DIR: abort(404)
    return send_file(p, as_attachment=True)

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

# ---------- приложение на телефон: QR-коды и HTTPS-туннель ----------
TUNNEL_FILE = DATA_ROOT / "tunnel.json"
TUNNEL_AUTO_FILE = DATA_ROOT / "tunnel_auto.txt"
TUNNEL_NAMED_FILE = DATA_ROOT / "tunnel_named.json"
TUNNEL_LAST_OK_FILE = DATA_ROOT / "tunnel_last_ok.txt"
_TUNNEL = {"proc": None, "url": "", "error": "", "kind": "", "want": False,
           "downloading": False, "watch": False}
_TUNNEL_LOCK = threading.Lock()
CF_URL_RE = re.compile(r"https://[a-z0-9][a-z0-9-]*\.trycloudflare\.com")
LHR_URL_RE = re.compile(r"https://[a-z0-9][a-z0-9.-]*\.lhr\.life")
CF_DOWNLOAD_URLS = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe",
    "https://ghfast.top/https://github.com/cloudflare/cloudflared/releases/download/2026.12.0/cloudflared-windows-amd64.exe",
)

def find_ssh():
    """Путь к ssh.exe (в Windows 10/11 это компонент «Клиент OpenSSH»)."""
    found = shutil.which("ssh")
    if found: return found
    p = Path(r"C:\Windows\System32\OpenSSH\ssh.exe")
    return str(p) if p.exists() else None

def cloudflared_exe():
    """Найден ли компонент туннеля Cloudflare (скачивается один раз, ~55 МБ)."""
    for p in (DATA_ROOT / "tools" / "cloudflared.exe", BASE / "tools" / "cloudflared.exe",
              BASE / "cloudflared.exe"):
        try:
            if p.is_file() and p.stat().st_size > 10_000_000: return p
        except OSError:
            pass
    return None

def tunnel_file_clear():
    try: TUNNEL_FILE.unlink(missing_ok=True)
    except OSError: pass

def tunnel_file_read():
    try:
        d = json.loads(TUNNEL_FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict) and str(d.get("url") or "").startswith("https://"):
            return d
    except (OSError, ValueError):
        pass
    return None

def tunnel_file_write(url):
    try:
        TUNNEL_FILE.write_text(json.dumps({"url": url, "at": iso_now()}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass

def tunnel_named_cfg():
    """Настройки постоянного адреса: токен именованного туннеля Cloudflare и его адрес."""
    try:
        d = json.loads(TUNNEL_NAMED_FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return {"token": str(d.get("token") or "").strip(), "host": str(d.get("host") or "").strip()}
    except (OSError, ValueError):
        pass
    return {"token": "", "host": ""}

def tunnel_named_save(token, host):
    token = (token or "").strip()
    host = (host or "").strip().lower()
    if "://" in host: host = host.split("://", 1)[1]
    host = host.split("/", 1)[0]
    if host.startswith("www."): host = host[4:]
    try:
        if not token and not host:
            TUNNEL_NAMED_FILE.unlink(missing_ok=True)
        else:
            TUNNEL_NAMED_FILE.write_text(json.dumps({"token": token, "host": host}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return token, host

def tunnel_last_ok_write(url):
    try:
        TUNNEL_LAST_OK_FILE.write_text(json.dumps({"url": url, "at": iso_now()}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass

def tunnel_last_ok_read():
    try:
        d = json.loads(TUNNEL_LAST_OK_FILE.read_text(encoding="utf-8"))
        at, url = d.get("at", ""), d.get("url", "")
        return f"{fmt_dt(at)}" + (f" ({url})" if url else "")
    except (OSError, ValueError, AttributeError):
        return ""

def tunnel_url_ok(url, timeout=6):
    """Адрес туннеля отвечает? Проверяем манифест приложения (короткое ожидание)."""
    try:
        import urllib.request
        with urllib.request.urlopen(url.rstrip("/") + "/manifest.webmanifest", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False

def _tunnel_url_ok_bg(url, timeout=6):
    """Проверка адреса в отдельном потоке: DNS иногда зависает, страница ждать не должна."""
    res = {"ok": False}
    def work():
        res["ok"] = tunnel_url_ok(url, timeout)
    t = threading.Thread(target=work, daemon=True, name="phone-tunnel-check")
    t.start(); t.join(timeout + 2)
    return bool(res["ok"])

def _tunnel_auto_set(on):
    """Запоминает, что туннель был включён: при следующем запуске программы включится сам."""
    try:
        if on: TUNNEL_AUTO_FILE.write_text("1", encoding="utf-8")
        else: TUNNEL_AUTO_FILE.unlink(missing_ok=True)
    except OSError:
        pass

def tunnel_auto_on():
    try:
        return TUNNEL_AUTO_FILE.read_text(encoding="utf-8").strip() == "1"
    except OSError:
        return False

def _tunnel_kill(proc):
    if proc is None: return
    try:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=4)
            except Exception: proc.kill()
    except Exception:
        pass
    try:
        if proc.stdout: proc.stdout.close()
    except Exception:
        pass

def _kill_orphan_cloudflared():
    """Убирает cloudflared.exe, оставшийся от прошлого запуска программы."""
    if os.name != "nt": return
    try:
        subprocess.run(["taskkill", "/F", "/IM", "cloudflared.exe"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=6, creationflags=NOWIN)
    except Exception:
        pass

def _tunnel_download_start():
    """Скачивает cloudflared.exe в фоне (один раз)."""
    with _TUNNEL_LOCK:
        if _TUNNEL["downloading"]: return
        _TUNNEL["downloading"] = True
    def work():
        ok = False
        dest = DATA_ROOT / "tools" / "cloudflared.exe"
        tmp = dest.with_suffix(".part")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            import urllib.request
            for url in CF_DOWNLOAD_URLS:
                try:
                    with urllib.request.urlopen(url, timeout=60) as r, tmp.open("wb") as f:
                        shutil.copyfileobj(r, f)
                    if tmp.stat().st_size > 10_000_000:
                        tmp.replace(dest); ok = True; break
                except Exception:
                    try: tmp.unlink(missing_ok=True)
                    except OSError: pass
        except Exception:
            ok = False
        with _TUNNEL_LOCK:
            _TUNNEL["downloading"] = False
            if not ok and _TUNNEL["want"] and not find_ssh():
                _TUNNEL["error"] = "Не удалось скачать компонент туннеля. Проверьте интернет и включите туннель ещё раз."
    threading.Thread(target=work, daemon=True, name="phone-cf-dl").start()

def tunnel_status():
    """Состояние HTTPS-туннеля: встроенного (из программы) или внешнего (start_https.bat)."""
    with _TUNNEL_LOCK:
        proc, url, err = _TUNNEL["proc"], _TUNNEL["url"], _TUNNEL["error"]
        want, downloading = _TUNNEL["want"], _TUNNEL["downloading"]
    alive = proc is not None and proc.poll() is None
    if alive and url:
        return {"on": True, "url": url, "source": "program", "note": "", "busy": False}
    if want or (alive and not url):
        note = err
        if not note:
            note = ("Скачиваю компонент туннеля (один раз, ~55 МБ)…" if downloading
                    else "Туннель запускается. Подождите несколько секунд и обновите страницу.")
        return {"on": False, "url": "", "source": "program", "note": note, "busy": True}
    if proc is not None and not alive:
        with _TUNNEL_LOCK:
            if _TUNNEL["proc"] is proc: _TUNNEL["proc"] = None
    d = tunnel_file_read()
    if d:
        url = d["url"]
        if _tunnel_url_ok_bg(url, timeout=6):
            return {"on": True, "url": url, "source": "helper", "note": "", "busy": False}
        tunnel_file_clear()                       # файл остался от закрытого окна
    return {"on": False, "url": "", "source": "", "note": "", "busy": False}

def tunnel_stop(keep_auto=False):
    """Останавливает встроенный HTTPS-туннель и убирает его адрес."""
    with _TUNNEL_LOCK:
        proc = _TUNNEL["proc"]
        _TUNNEL.update(proc=None, url="", error="", want=False)
    if not keep_auto: _tunnel_auto_set(False)
    _tunnel_kill(proc)
    _kill_orphan_cloudflared()
    tunnel_file_clear()

def stop_tunnel():
    """Вызывается при перезапуске и закрытии программы: туннель закрываем, настройку «включён» сохраняем."""
    try: tunnel_stop(keep_auto=True)
    except Exception: pass

def _tunnel_launch():
    """Запускает туннель: Cloudflare (надёжнее, сам держит связь), иначе localhost.run через ssh."""
    port = RUN_PORT or int(cfg("PORT", "5000"))
    exe = cloudflared_exe()
    named = tunnel_named_cfg()
    fixed_url = ""
    if named.get("token"):
        if not exe:
            _tunnel_download_start()
            with _TUNNEL_LOCK: _TUNNEL["error"] = "Скачиваю компонент туннеля для постоянного адреса…"
            return False
        _kill_orphan_cloudflared()
        cmd = [str(exe), "tunnel", "--no-autoupdate", "run", "--token", named["token"]]
        kind = "cfnamed"
        if named.get("host"): fixed_url = "https://" + named["host"]
    elif exe:
        _kill_orphan_cloudflared()
        cmd = [str(exe), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"]
        kind = "cf"
    else:
        ssh = find_ssh()
        if not ssh:
            with _TUNNEL_LOCK: _TUNNEL["error"] = "Не найден ssh.exe. Включите в Windows компонент «Клиент OpenSSH»."
            return False
        cmd = [ssh, "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=15",
               "-o", "ServerAliveInterval=20", "-o", "ExitOnForwardFailure=yes",
               "-R", f"80:127.0.0.1:{port}", "nokey@localhost.run"]
        kind = "ssh"
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                                errors="replace", bufsize=1, creationflags=NOWIN)
    except OSError as e:
        with _TUNNEL_LOCK: _TUNNEL["error"] = f"Не удалось запустить туннель: {e}"
        return False
    with _TUNNEL_LOCK:
        _TUNNEL.update(proc=proc, url=fixed_url, kind=kind, error="" if fixed_url else "Подключаю туннель…")
    if fixed_url:
        tunnel_last_ok_write(fixed_url)
        tunnel_file_write(fixed_url)
    rx = CF_URL_RE if kind == "cf" else LHR_URL_RE
    def reader():
        found = fixed_url
        try:
            for line in proc.stdout:
                if found: continue
                m = rx.search(line or "")
                if not m: continue
                found = m.group(0)
                with _TUNNEL_LOCK:
                    if _TUNNEL["proc"] is proc:
                        _TUNNEL["url"] = found
                        _TUNNEL["error"] = ""
                tunnel_file_write(found)
                tunnel_last_ok_write(found)
        except Exception:
            pass
        finally:
            with _TUNNEL_LOCK:
                if _TUNNEL["proc"] is proc:
                    _TUNNEL["proc"] = None
                    _TUNNEL["url"] = ""
                    if _TUNNEL["want"]:
                        _TUNNEL["error"] = "Туннель оборвался, переподключаю…"
            if not _TUNNEL["want"]:
                tunnel_file_clear()
    threading.Thread(target=reader, daemon=True, name="phone-tunnel").start()
    return True

def _tunnel_watch():
    """Сторож туннеля: если процесс туннеля завершился, запускает его снова."""
    last_launch = 0.0
    try:
        while True:
            time.sleep(5)
            with _TUNNEL_LOCK:
                want = _TUNNEL["want"]
                proc = _TUNNEL["proc"]
                downloading = _TUNNEL["downloading"]
            if not want:
                return
            if proc is None or proc.poll() is not None:
                need_cf = bool(tunnel_named_cfg().get("token"))
                if not cloudflared_exe() and (need_cf or not find_ssh()):
                    if not downloading: _tunnel_download_start()
                    continue
                if time.time() - last_launch >= 3:
                    last_launch = time.time()
                    _tunnel_launch()
    finally:
        with _TUNNEL_LOCK:
            _TUNNEL["watch"] = False

def _tunnel_watch_start():
    with _TUNNEL_LOCK:
        if _TUNNEL["watch"]: return
        _TUNNEL["watch"] = True
    threading.Thread(target=_tunnel_watch, daemon=True, name="phone-tunnel-watch").start()

def tunnel_start():
    """Включает HTTPS-туннель. Возвращает (ok, текст)."""
    with _TUNNEL_LOCK:
        old = _TUNNEL["proc"]
        _TUNNEL.update(want=True, error="")
    _tunnel_kill(old)
    _tunnel_auto_set(True)
    if cloudflared_exe() is None:
        _tunnel_download_start()
    if cloudflared_exe() is not None or find_ssh():
        _tunnel_launch()
    else:
        with _TUNNEL_LOCK:
            _TUNNEL["error"] = "Скачиваю компонент туннеля (один раз, ~55 МБ)…"
    _tunnel_watch_start()
    for _ in range(40):                            # ждём адрес до 20 секунд
        time.sleep(0.5)
        if tunnel_status().get("on"): break
    st = tunnel_status()
    if st.get("on"):
        return True, "HTTPS-туннель включён. Пока он работает, панель доступна из интернета — выключайте его, когда закончите."
    if st.get("busy"):
        return True, st.get("note") or "Туннель запускается. Подождите несколько секунд и обновите страницу."
    return False, st.get("note") or "Не удалось включить туннель. Проверьте интернет."

def tunnel_autostart():
    """Если туннель был включён, снова включает его при запуске программы."""
    try:
        if tunnel_auto_on() and not app.config.get("TESTING"):
            threading.Thread(target=tunnel_start, daemon=True, name="phone-tunnel-auto").start()
    except Exception:
        pass

def _resolve_bg(host, timeout=4):
    ans = {"ok": False, "ip": ""}
    def work():
        try:
            import socket
            inf = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            ans["ok"] = True; ans["ip"] = inf[0][4][0]
        except Exception:
            pass
    t = threading.Thread(target=work, daemon=True, name="phone-dns-check")
    t.start(); t.join(timeout)
    return ans

def tunnel_diag():
    """Проверка связи для страницы «Приложение на телефон»: интернет, DNS, туннель, адрес."""
    res = []
    ok = False
    try:
        import socket
        with socket.create_connection(("api.github.com", 443), timeout=4): ok = True
    except Exception:
        pass
    res.append({"name": "Интернет", "ok": ok,
                "text": "Соединение с интернетом есть" if ok else "Нет соединения с интернетом (мешает VPN или брандмауэр)"})
    named = tunnel_named_cfg()
    host = named.get("host") or "trycloudflare.com"
    dns = _resolve_bg(host, 4)
    res.append({"name": "DNS", "ok": dns["ok"],
                "text": (f"Адрес {host} найден: {dns['ip']}" if dns["ok"] else f"Не удалось найти {host}. Проверьте VPN или DNS")})
    exe = cloudflared_exe()
    res.append({"name": "Компонент Cloudflare", "ok": bool(exe),
                "text": (f"Найден: {exe}" if exe else "Не скачан. Он скачается сам при включении туннеля")})
    st = tunnel_status()
    alive = bool(st.get("on") or st.get("busy"))
    res.append({"name": "Туннель", "ok": alive,
                "text": ("Включён: " + st["url"]) if st.get("on") else (st.get("note") or "Выключен")})
    if st.get("on") and st.get("url"):
        url_ok = _tunnel_url_ok_bg(st["url"], 5)
        if url_ok: tunnel_last_ok_write(st["url"])
        res.append({"name": "Адрес из интернета", "ok": url_ok,
                    "text": "Адрес отвечает" if url_ok else "Адрес не отвечает. Подождите минуту или перезапустите туннель"})
    return res

def phone_links():
    """Адреса для телефона: HTTPS-туннель (установка приложения) и Wi-Fi (открыть в браузере)."""
    net, tun = network_info(), tunnel_status()
    out = []
    if tun.get("on") and tun.get("url"):
        out.append({"kind": "tunnel", "title": "Через интернет (HTTPS)", "url": tun["url"],
                    "note": "Работает из любой сети и с мобильным интернетом. По этому адресу устанавливается приложение."})
    if net.get("lan"):
        for a in net["addrs"]:
            out.append({"kind": "lan", "title": "Дома по Wi-Fi", "url": a["url"],
                        "note": a["note"] or "Телефон и компьютер в одной сети Wi-Fi. Можно открыть в браузере; значок приложения по этому адресу не ставится."})
    return out, net, tun

def request_is_computer():
    """Запрос пришёл с самого компьютера (окно программы), а не через туннель или Wi-Fi."""
    host = (request.host or "").split(":")[0].lower()
    return is_local() and host in ("127.0.0.1", "localhost")

@app.route("/settings/phone")
@manager_only
def settings_phone_page():
    links, net, tun = phone_links()
    return render("settings_phone", links=links, net=net, tun=tun,
                  ssh_ok=bool(find_ssh()), local=request_is_computer(),
                  named=tunnel_named_cfg(), last_ok=tunnel_last_ok_read(), diag=[])

@app.route("/settings/phone/diag", methods=["POST"])
@manager_only
def settings_phone_diag():
    links, net, tun = phone_links()
    diag = tunnel_diag()
    return render("settings_phone", links=links, net=net, tun=tun,
                  ssh_ok=bool(find_ssh()), local=request_is_computer(),
                  named=tunnel_named_cfg(), last_ok=tunnel_last_ok_read(), diag=diag)

@app.route("/settings/phone/named", methods=["POST"])
@manager_only
def settings_phone_named():
    back = redirect(url_for("settings_phone_page"))
    if not request_is_computer():
        flash("Постоянный адрес можно настроить только в окне программы на компьютере")
        return back
    if request.form.get("clear"):
        tunnel_named_save("", "")
        flash("Постоянный адрес отключён. Используется бесплатный адрес Cloudflare")
    else:
        token = (request.form.get("token") or "").strip()
        host = (request.form.get("host") or "").strip()
        old = tunnel_named_cfg()
        if token and not host:
            flash("Укажите адрес сайта, который подключён к туннелю (например, orders.example.ru)")
            return back
        if not token: token = old.get("token", "")
        if not token:
            flash("Укажите токен туннеля Cloudflare")
            return back
        token, host = tunnel_named_save(token, host)
        flash(f"Постоянный адрес сохранён: https://{host}")
        if _TUNNEL.get("want"):
            tunnel_stop(keep_auto=True)
            tunnel_start()
    return back

@app.route("/settings/phone/qr.png")
@manager_only
def settings_phone_qr():
    u = (request.args.get("u") or "").strip()
    links, _, _ = phone_links()
    if u not in {x["url"] for x in links}: abort(404)
    data = qr_png(u)
    if not data: abort(503)
    resp = send_file(io.BytesIO(data), mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp

@app.route("/settings/phone/tunnel", methods=["POST"])
@manager_only
def settings_phone_tunnel():
    back = redirect(url_for("settings_phone_page"))
    action = (request.form.get("action") or "").strip()
    if action == "stop":
        tunnel_stop()
        flash("HTTPS-туннель выключен")
        return back
    if not request_is_computer():
        flash("Включать и выключать HTTPS-туннель можно только в окне программы на компьютере")
        return back
    ok, msg = tunnel_start()
    flash(msg)
    return back

@app.route("/settings/notify", methods=["POST"])
@manager_only
def settings_notify():
    st = load_settings()
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_BOT_USERNAME", "YOOKASSA_SHOP_ID", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_FROM", "SMTP_TO", "BACKUP_CLOUD_DIR", "HOURLY_RATE",
              "COMPANY_NAME", "COMPANY_INN", "COMPANY_ADDRESS", "COMPANY_PHONE", "COMPANY_EMAIL", "COMPANY_BANK", "COMPANY_SIGN", "QUOTE_TERMS", "SESSION_HOURS",
              "PAY_LINK_TEMPLATE", "AUTO_NOTIFY_STATUSES", "IMAP_HOST", "IMAP_PORT", "IMAP_USER",
              "IMAP_FOLDER", "IMAP_INTERVAL", "REPLY_REMIND_DAYS", "DIGEST_TIME", "REMIND_TIME"):
        v = (request.form.get(k) or "").strip()
        if v: st[k] = v
        else: st.pop(k, None)
    st["AUTO_NOTIFY"] = "1" if request.form.get("AUTO_NOTIFY") else "0"
    st["AUTO_REMIND_DEBT"] = "1" if request.form.get("AUTO_REMIND_DEBT") else "0"
    st["WINDOWS_NOTIFY"] = "1" if request.form.get("WINDOWS_NOTIFY") else "0"
    st["WEEKLY_SUMMARY"] = "1" if request.form.get("WEEKLY_SUMMARY") else "0"
    st["DIGEST_ENABLED"] = "1" if request.form.get("DIGEST_ENABLED") else "0"
    st["REMIND_ON"] = "1" if request.form.get("REMIND_ON") else "0"
    st.setdefault("AUTO_NOTIFY_STATUSES", "На проверке,Выполнен")
    st["IMAP_SSL"] = "1" if request.form.get("IMAP_SSL") else "0"
    pw = (request.form.get("SMTP_PASS") or "").strip()
    if pw: st["SMTP_PASS"] = pw
    if request.form.get("clear_smtp_pass"): st.pop("SMTP_PASS", None)
    ipw = (request.form.get("IMAP_PASS") or "").strip()
    if ipw: st["IMAP_PASS"] = ipw
    if request.form.get("clear_imap_pass"): st.pop("IMAP_PASS", None)
    yk = (request.form.get("YOOKASSA_SECRET_KEY") or "").strip()
    if yk: st["YOOKASSA_SECRET_KEY"] = yk
    if request.form.get("clear_yookassa_key"): st.pop("YOOKASSA_SECRET_KEY", None)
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

class JsApi:                                              # диалог выбора папки и кнопки окна программы
    def __init__(self):
        self._max = False

    def pick_folder(self):
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
        r = webview.windows[0].create_file_dialog(kind)
        return r[0] if r else ""

    def win_minimize(self):
        import webview
        try: webview.windows[0].minimize()
        except Exception: pass

    def win_toggle_maximize(self):
        import webview
        try:
            w = webview.windows[0]
            if self._max:
                w.restore(); self._max = False
            else:
                w.maximize(); self._max = True
        except Exception: pass

    def win_close(self):
        import webview
        try: webview.windows[0].destroy()
        except Exception: pass

    def win_begin_resize(self, edge):                  # тянуть край или угол окна без системной рамки
        try:
            if self._max: return
            import webview, threading
            native = getattr(getattr(webview.windows[0], "native", None), "Handle", None)
            if native is None: return
            hwnd = int(native.ToInt64()) if hasattr(native, "ToInt64") else int(native)
            threading.Thread(target=_window_resize_loop, args=(hwnd, str(edge or "")), daemon=True).start()
        except Exception:
            pass

def _window_resize_loop(hwnd, edge):
    """Менять размер окна, пока зажата левая кнопка мыши."""
    try:
        import ctypes, time
        from ctypes import wintypes
        u = ctypes.windll.user32
        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
        u.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        u.GetDpiForWindow.argtypes = [wintypes.HWND]
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        pt = POINT(); u.GetCursorPos(ctypes.byref(pt))
        sx, sy = pt.x, pt.y
        r = RECT()
        if not u.GetWindowRect(hwnd, ctypes.byref(r)): return
        x0, y0, rw, rh = r.left, r.top, r.right - r.left, r.bottom - r.top
        left, right, top, bottom = "w" in edge, "e" in edge, "n" in edge, "s" in edge
        if not (left or right or top or bottom): return
        last = None
        while u.GetAsyncKeyState(0x01) & 0x8000:
            u.GetCursorPos(ctypes.byref(pt))
            dx, dy = pt.x - sx, pt.y - sy
            dpi = u.GetDpiForWindow(hwnd) or 96
            min_w, min_h = int(900 * dpi / 96), int(600 * dpi / 96)
            nx, ny, nw, nh = x0, y0, rw, rh
            if left:
                nw = max(min_w, rw - dx); nx = x0 + rw - nw
            if right:
                nw = max(min_w, rw + dx)
            if top:
                nh = max(min_h, rh - dy); ny = y0 + rh - nh
            if bottom:
                nh = max(min_h, rh + dy)
            cur = (nx, ny, nw, nh)
            if cur != last:
                u.SetWindowPos(hwnd, None, nx, ny, nw, nh, 0x0004 | 0x0010)
                last = cur
            time.sleep(0.008)
    except Exception:
        pass

def round_window_corners(win):
    """Скруглить углы окна без системной рамки (Windows 11)."""
    try:
        import ctypes
        native = getattr(win, "native", None)
        h = getattr(native, "Handle", None)
        if h is None: return
        hwnd = int(h.ToInt64()) if hasattr(h, "ToInt64") else int(h)
        pref = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass


# ---------- клиенты ----------
CLIENTS_DIR = "Клиенты"
PHOTO_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp"}

def now(): return datetime.now().strftime("%d.%m.%Y %H:%M")

def get_client(cid):
    return db().execute("SELECT * FROM clients WHERE id=?", (cid,)).fetchone() or abort(404)

def all_clients():
    return sorted(db().execute("SELECT * FROM clients").fetchall(), key=lambda r: r["name"].lower())

def create_client(name, phone="", email="", notes="", regular=0, telegram="", whatsapp="",
                  address="", birthday="", next_contact=""):
    cur = db().execute("INSERT INTO clients(name,phone,email,notes,regular,telegram,whatsapp,address,birthday,next_contact,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (name, phone, email, notes, regular, telegram, whatsapp, address, birthday, next_contact, now()))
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
    try: sleep_days = max(0, int((request.args.get("sleep") or "").strip() or 0))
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
                      f.get("telegram", "").strip(), f.get("whatsapp", "").strip(),
                      f.get("address", "").strip(), _clean_date(f.get("birthday", "")),
                      _clean_date(f.get("next_contact", "")))
    save_photo(c, request.files.get("photo")); flash(f"Клиент «{name}» добавлен")
    return redirect(url_for("client", cid=c["id"]))

@app.route("/client/<int:cid>")
@manager_only
def client(cid):
    clean_photos()
    c = get_client(cid)
    orders = db().execute("SELECT * FROM orders WHERE client_id=? ORDER BY id DESC", (cid,)).fetchall()
    pstate = portal_state(c)
    portal_url = None
    if request.args.get("portal") and pstate == "ok":
        portal_url = public_base() + url_for("client_portal", token=c["portal_token"])
    elif request.args.get("portal") and pstate == "none":
        # первая выдача ссылки: токен ещё не создан, создаём именно при этой кнопке
        portal_url = public_base() + url_for("client_portal", token=ensure_portal_token(cid))
        pstate = "ok"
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
    portal_code = ensure_portal_code(cid)
    portal_users = db().execute("SELECT * FROM portal_users WHERE client_id=? ORDER BY id", (cid,)).fetchall()
    portal_stats = portal_client_stats(cid)
    return render("client", c=c, orders=orders, portal_url=portal_url, portal_state=pstate, stats=stats,
                  portal_code=portal_code, portal_users=portal_users, portal_stats=portal_stats,
                  timeline=events[:60], ltv=paid, repeat=len(orders) >= 2, merge_targets=merge_targets,
                  follow_due=bool((c["next_contact"] or "").strip() and c["next_contact"] <= date.today().isoformat()),
                  rec_from=date.today().replace(month=1, day=1).isoformat())

@app.route("/client/<int:cid>/edit", methods=["POST"])
@manager_only
def client_edit(cid):
    c = get_client(cid); f = request.form; name = f.get("name", "").strip() or c["name"]
    dupe = find_client_dupe(f.get("phone", ""), f.get("email", ""), exclude=cid)
    if dupe: flash(f"Внимание: телефон или e-mail совпадает с клиентом «{dupe['name']}» (№{dupe['id']})")
    db().execute("UPDATE clients SET name=?,phone=?,email=?,notes=?,regular=?,telegram=?,whatsapp=?,address=?,birthday=?,next_contact=? WHERE id=?",
        (name, f.get("phone", "").strip(), f.get("email", "").strip(), f.get("notes", "").strip(),
         1 if f.get("regular") else 0, f.get("telegram", "").strip(), f.get("whatsapp", "").strip(),
         f.get("address", "").strip(), _clean_date(f.get("birthday", "")), _clean_date(f.get("next_contact", "")), cid))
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
    tag = (request.args.get("tag") or "").strip().lower()[:orders_features.TAG_MAX_LEN]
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
        if tag and tag not in orders_features.tag_list(o["tags"]): return False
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
    simple = not (q or due or hasf or group or tag)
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
                  status=status, q=q, ex=ex, due=due, sort=sort, group=group, client=client, tag=tag, hasf=hasf, client_counts=client_counts, execs=executors() if is_mgr() else [],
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
    checklist_add_defaults(oid)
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
    quick_statuses = STATUSES if is_mgr() else [s for s in EXECUTOR_STATUSES if o["status"] != "Выполнен"]
    return render("order", o=o, statuses=STATUSES, quick_statuses=quick_statuses, execs=executors(), users=all_users(), cls=all_clients(), base=order_base(o), checklist=checklist_rows(oid), targets=[(k, KIND_LABELS[k]) for k in KINDS if can_upload_kind(o, k)],
                  target_kinds=[k for k in KINDS if can_upload_kind(o, k)], local=is_local(), arch_note=archive_note(o) if is_mgr() and not o["archived"] else "",
                  cl=get_client(o["client_id"]) if o["client_id"] else None, assignee=ex["full_name"] if ex else None,
                  materials=[x for x in files if x["kind"] == "material"],
                  sources=[x for x in files if x["kind"] == "source"], agent=agent_panel(o),
                  portfolio=[x for x in files if x["kind"] == "portfolio"],
                  results=[x for x in files if x["kind"] == "result"], documents=[x for x in files if x["kind"] == "document"],
                  feedback=db().execute("SELECT * FROM order_feedback WHERE order_id=? ORDER BY id DESC LIMIT 1", (oid,)).fetchone(),
                  can_delete_result=is_mgr() or o["status"] != "Выполнен",
                  tasks=_tasks, task_files_map={t["id"]: task_files(t["id"]) for t in _tasks}, fsig=files_signature(oid),
                  share_url=public_base() + url_for("client_view", token=ensure_share_token(oid)),
                  paid=order_paid(oid), payments=db().execute("SELECT * FROM payments WHERE order_id=? ORDER BY id DESC", (oid,)).fetchall(),
                  seconds=order_seconds(oid), rate=hourly_rate(),
                  anns=db().execute("SELECT a.*, f.name fname FROM annotations a JOIN files f ON f.id=a.file_id WHERE a.order_id=? ORDER BY a.id", (oid,)).fetchall(),
                  qreplies=db().execute("SELECT * FROM quick_replies ORDER BY id DESC LIMIT 12").fetchall(),
                  costs=costs_for(oid), margin=order_margin(o), doc_statuses=DOC_STATUSES,
                  audit_rows=db().execute("SELECT * FROM audit WHERE entity='order' AND entity_id=? ORDER BY id DESC LIMIT 60", (oid,)).fetchall(),
                  outbox=outbox, feed=feed, msgs=msgs,
                  notify_texts=message_templates(o), notify_url=session.pop("notify_url", ""),
                  tg_link=tg_link_url(o) if not o["archived"] else "",
                  pay_url=pay_link_url(o, order_debt(o)), pay_token=pt, yk_on=yookassa_configured(),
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
    new_tags = parse_tags(f.get("tags")) if "tags" in f else (o["tags"] or "")
    db().execute("UPDATE orders SET title=?,client=?,client_id=?,description=?,deadline=?,status=?,assignee_id=?,source=?,repeat_days=?,tags=?,completed_at=CASE WHEN ?='Выполнен' THEN COALESCE(completed_at,?) ELSE NULL END WHERE id=?",
        (f["title"].strip() or "Без названия", cname, cid, f.get("description", ""),
         f.get("deadline", ""), new_status, aid,
         (f.get("source") or "").strip() if f.get("source") in ORDER_SOURCES else "", repeat_days, new_tags,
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
    if new_tags != (o["tags"] or ""):
        audit("edit", "order", oid, o["tags"] or "—", new_tags or "—", note="теги")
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
    if s == "Выполнен":
        _done, _total = checklist_progress(checklist_rows(oid))
        if _total and _done < _total:
            flash(f"Внимание: отмечено {_done} из {_total} пунктов чек-листа готовности")
    auto_notify_order(get_order(oid), o["status"], s)
    return redirect(dest)

@app.route("/order/<int:oid>/quick", methods=["POST"])
def order_quick(oid):
    """Быстрое изменение статуса, срока или исполнителя в карточке заказа."""
    o = get_order(oid)
    if o["archived"]: flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=oid))
    field = request.form.get("field", "")
    value = (request.form.get("value") or "").strip()
    if field == "status":
        allowed = STATUSES if is_mgr() else EXECUTOR_STATUSES
        if value not in allowed or (o["status"] == "Выполнен" and not is_mgr()): abort(403)
        if value != o["status"]:
            db().execute("UPDATE orders SET status=?,updated_at=?,completed_at=CASE WHEN ?='Выполнен' THEN ? ELSE NULL END WHERE id=?",
                         (value, iso_now(), value, iso_now(), oid)); db().commit()
            audit("status", "order", oid, o["status"], value)
            auto_notify_order(get_order(oid), o["status"], value)
            flash(f"Статус: {value}")
    elif field == "assignee":
        if not is_mgr(): abort(403)
        aid = int(value) if value.isdigit() else None
        if aid and not db().execute("SELECT 1 FROM users WHERE id=?", (aid,)).fetchone(): abort(404)
        if aid != (o["assignee_id"] or None):
            old = db().execute("SELECT full_name FROM users WHERE id=?", (o["assignee_id"],)).fetchone() if o["assignee_id"] else None
            new = db().execute("SELECT full_name FROM users WHERE id=?", (aid,)).fetchone() if aid else None
            db().execute("UPDATE orders SET assignee_id=?,updated_at=? WHERE id=?", (aid, iso_now(), oid)); db().commit()
            audit("edit", "order", oid, old["full_name"] if old else "—", new["full_name"] if new else "—", note="исполнитель")
            touch(oid); flash("Исполнитель: " + (new["full_name"] if new else "не назначен"))
    elif field == "deadline":
        if not is_mgr(): abort(403)
        new_dl = _clean_date(value)
        if new_dl != (o["deadline"] or ""):
            db().execute("UPDATE orders SET deadline=?,updated_at=? WHERE id=?", (new_dl, iso_now(), oid)); db().commit()
            audit("edit", "order", oid, o["deadline"] or "—", new_dl or "—", note="срок")
            touch(oid); flash("Срок: " + (new_dl or "не указан"))
    else:
        abort(400)
    return redirect(url_for("order", oid=oid) + "#order-summary")

@app.route("/order/<int:oid>/rollback/<int:aid>", methods=["POST"])
@manager_only
def order_rollback(oid, aid):
    """Возвращает прежнее значение поля заказа из журнала изменений."""
    o = get_order(oid)
    a = db().execute("SELECT * FROM audit WHERE id=? AND entity='order' AND entity_id=? AND action IN ('status','edit')",
                     (aid, oid)).fetchone()
    if not a: abort(404)
    old = a["old_value"] or ""
    if o["archived"]:
        flash("Заказ в архиве. Сначала восстановите его."); return redirect(url_for("order", oid=oid))
    if a["action"] == "status":
        if old not in STATUSES: abort(400)
        if old != o["status"]:
            db().execute("UPDATE orders SET status=?,updated_at=?,completed_at=CASE WHEN ?='Выполнен' THEN COALESCE(completed_at,?) ELSE NULL END WHERE id=?",
                         (old, iso_now(), old, iso_now(), oid)); db().commit()
            audit("status", "order", oid, o["status"], old, note=f"откат изменения #{aid}")
            flash(f"Статус возвращён: {old}")
    elif a["note"] == "название":
        val = old or "Без названия"
        db().execute("UPDATE orders SET title=?,updated_at=? WHERE id=?", (val, iso_now(), oid)); db().commit()
        audit("edit", "order", oid, o["title"], val, note=f"откат изменения #{aid}")
        flash("Название возвращено")
    elif a["note"] == "срок":
        val = "" if old in ("—", "") else old
        db().execute("UPDATE orders SET deadline=?,updated_at=? WHERE id=?", (val, iso_now(), oid)); db().commit()
        audit("edit", "order", oid, o["deadline"] or "—", val or "—", note=f"откат изменения #{aid}")
        flash("Срок возвращён")
    elif a["note"] == "исполнитель":
        uid = None
        if old and old != "—":
            r = db().execute("SELECT id FROM users WHERE full_name=? ORDER BY id LIMIT 1", (old,)).fetchone()
            uid = r["id"] if r else None
        db().execute("UPDATE orders SET assignee_id=?,updated_at=? WHERE id=?", (uid, iso_now(), oid)); db().commit()
        audit("edit", "order", oid, "—", old or "—", note=f"откат изменения #{aid}")
        flash("Исполнитель возвращён")
    else:
        flash("Это изменение нельзя вернуть автоматически")
        return redirect(url_for("order", oid=oid) + "#history")
    search_index_order(get_order(oid))
    return redirect(url_for("order", oid=oid) + "#history")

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
    if can_view_all():
        open_orders = db().execute("SELECT id, title FROM orders WHERE archived=0 ORDER BY id DESC LIMIT 200").fetchall()
    else:
        open_orders = db().execute("SELECT id, title FROM orders WHERE archived=0 AND assignee_id=? ORDER BY id DESC LIMIT 200",
                                   (g.user["id"],)).fetchall()
    return render("tasks", tasks=out, open_n=open_n, status=status, due=due, q=q, assignee=assignee,
                  users=all_users(), orders_open=open_orders, new_open=request.args.get("new") == "1")

@app.route("/task/new", methods=["POST"])
def task_new():
    """Быстрое создание задачи из раздела «Задачи» (кнопка «Создать»)."""
    if not getattr(g, "user", None) or g.user["role"] == "viewer": abort(403)
    form = request.form
    oid = (form.get("order_id") or "").strip()
    title = (form.get("title") or "").strip()[:200]
    if not oid.isdigit() or not title:
        flash("Укажите заказ и название задачи"); return redirect(url_for("tasks_page") + "?new=1")
    o = db().execute("SELECT * FROM orders WHERE id=?", (int(oid),)).fetchone() or abort(404)
    if not can_view_all() and o["assignee_id"] != g.user["id"]: abort(403)
    aid = int(form["assignee"]) if form.get("assignee", "").isdigit() else (g.user["id"] if g.user["role"] == "executor" else None)
    due = _clean_date(form.get("due", ""))
    db().execute("INSERT INTO tasks(order_id,title,description,assignee_id,due,status,priority,created,updated,created_by) "
                 "VALUES(?,?,?,?,?,'Новая',0,?,?,?)",
                 (o["id"], title, (form.get("description") or "").strip(), aid, due, iso_now(), iso_now(), g.user["id"]))
    db().commit()
    audit("task_add", "order", o["id"], note=title)
    touch(o["id"])
    flash(f"Задача «{title}» добавлена к заказу №{o['id']}")
    return redirect(url_for("tasks_page"))

@app.route("/order/<int:oid>/upload/<kind>", methods=["POST"])
def upload(oid, kind):
    if kind not in KINDS: abort(404)
    if kind in ("material", "document") and not is_mgr(): abort(403)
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
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=? AND kind='result'", (fid, o["id"])).fetchone()
    if not r: abort(404)
    db().execute("UPDATE files SET approval='approved' WHERE id=?", (fid,))
    db().commit(); touch(o["id"])
    push(f"✅ Клиент одобрил файл «{r['name']}» (заказ №{o['id']})")
    return redirect(url_for("client_view", token=token))


@app.route("/s/<token>/file/<int:fid>/reject", methods=["POST"])
def client_reject_file(token, fid):
    o = client_order_or_404(token)
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=? AND kind='result'", (fid, o["id"])).fetchone()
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

def log_share(o, action, token=None):
    try:
        db().execute("INSERT INTO share_access(order_id,token,at,ip,action) VALUES(?,?,?,?,?)",
                     (o["id"], token or o["share_token"], iso_now(), request.remote_addr, action)); db().commit()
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

@app.route("/order/<int:oid>/share/action", methods=["POST"])
@manager_only
def share_action(oid):
    """Управление ссылкой заказа из раздела «Публичные ссылки»."""
    o = get_order(oid)
    act = (request.form.get("action") or "").strip()
    if act == "revoke":
        db().execute("UPDATE orders SET share_revoked=1 WHERE id=?", (oid,)); msg = "Ссылка заказа отключена"
    elif act == "enable":
        db().execute("UPDATE orders SET share_revoked=0 WHERE id=?", (oid,)); msg = "Ссылка заказа снова работает"
    elif act == "extend":
        exp = (date.today() + timedelta(days=30)).isoformat()
        db().execute("UPDATE orders SET share_expires=?, share_revoked=0 WHERE id=?", (exp, oid)); msg = f"Ссылка заказа продлена до {fmt_date(exp)}"
    elif act == "rotate":
        tok = secrets.token_urlsafe(16)
        db().execute("UPDATE orders SET share_token=?, share_expires=NULL, share_revoked=0, share_pin_hash=NULL WHERE id=?", (tok, oid))
        msg = "Выпущена новая ссылка заказа. Старая и код доступа больше не действуют"
    else:
        flash("Неизвестное действие"); return redirect(url_for("links_page"))
    db().commit(); audit("share_" + act, "order", oid, note=msg)
    flash(msg)
    return redirect(url_for("links_page"))

@app.route("/links/portal/<int:cid>", methods=["POST"])
@manager_only
def portal_link_action(cid):
    c = get_client(cid)
    act = (request.form.get("action") or "").strip()
    if act == "rotate":
        ensure_portal_token(cid, refresh=True); msg = "Новая ссылка кабинета выпущена. Старая больше не действует"
        audit("portal_new", "client", cid, note="из раздела ссылок")
    elif act == "revoke":
        db().execute("UPDATE clients SET portal_token=NULL, portal_token_at=NULL WHERE id=?", (cid,)); db().commit()
        msg = "Ссылка кабинета отключена"; audit("portal_revoke", "client", cid)
    else:
        flash("Неизвестное действие"); return redirect(url_for("links_page"))
    flash(msg)
    return redirect(url_for("links_page"))

@app.route("/links")
@manager_only
def links_page():
    """Все публичные ссылки: заказы, оплата, личный кабинет, журнал открытий."""
    e = _html.escape
    today = date.today()
    opens = {}
    for r in db().execute("SELECT order_id, action, COUNT(*) n FROM share_access WHERE order_id IS NOT NULL GROUP BY order_id, action"):
        opens[(r["order_id"], r["action"])] = r["n"]
    orders = db().execute("SELECT * FROM orders WHERE (share_token IS NOT NULL AND share_token<>'') "
                          "OR (pay_token IS NOT NULL AND pay_token<>'') ORDER BY id DESC").fetchall()
    sh_rows, pay_rows = [], []
    for o in orders:
        if (o["share_token"] or "").strip():
            state = share_state(o)
            until = o["share_expires"] or "без срока"
            if o["share_expires"]:
                try: until = fmt_date(o["share_expires"])
                except Exception: pass
            sh_rows.append((o, state, until, bool(o["share_pin_hash"]),
                            opens.get((o["id"], "open"), 0), opens.get((o["id"], "download"), 0)))
        if (o["pay_token"] or "").strip():
            pstate = "expired" if pay_token_expired(o) else "ok"
            pay_rows.append((o, pstate, pay_token_until(o), opens.get((o["id"], "pay_open"), 0),
                             opens.get((o["id"], "pay_report"), 0)))
    portals = []
    for c in db().execute("SELECT * FROM clients WHERE portal_token IS NOT NULL AND portal_token<>'' ORDER BY name").fetchall():
        until = portal_until(c)
        portals.append((c, portal_state(c), fmt_date(until.isoformat()) if until else "—",
                        db().execute("SELECT COUNT(*) FROM share_access WHERE token=? AND action='portal_open'", (c["portal_token"],)).fetchone()[0]))
    STATE_LABEL = {"ok": "работает", "expired": "срок истёк", "revoked": "отключена"}
    b = ("<p class='mute'>Все ссылки, которые открываются без входа в панель: для клиента, для оплаты и личный кабинет. "
         "Здесь их можно отключить, продлить или выпустить новые, а также посмотреть, кто и когда их открывал.</p>"
         "<div class='box'><h2>Ссылки для клиента (заказ)</h2>")
    if sh_rows:
        b += ("<div class='wrap'><table><tr><th>Заказ</th><th>Состояние</th><th>Действует до</th><th>Код</th>"
              "<th>Открытий</th><th>Скачиваний</th><th>Действия</th></tr>")
        for o, state, until, has_pin, n_open, n_dl in sh_rows:
            b += (f"<tr><td><a href='{url_for('order', oid=o['id'])}'>№{o['id']} {e(o['title'])}</a></td>"
                  f"<td><span class='st'>{STATE_LABEL.get(state, state)}</span></td><td class='mute'>{e(str(until))}</td>"
                  f"<td>{'да' if has_pin else '—'}</td><td>{n_open}</td><td>{n_dl}</td><td style='white-space:nowrap'>"
                  f"<form method='post' action='{url_for('share_action', oid=o['id'])}' style='display:inline'><input type='hidden' name='action' value='extend'><button class='ghost' style='padding:3px 8px;font-size:12px'>+30 дней</button></form> "
                  f"<form method='post' action='{url_for('share_action', oid=o['id'])}' style='display:inline'><input type='hidden' name='action' value='{'enable' if state == 'revoked' else 'revoke'}'><button class='ghost' style='padding:3px 8px;font-size:12px'>{'Включить' if state == 'revoked' else 'Отключить'}</button></form> "
                  f"<form method='post' action='{url_for('share_action', oid=o['id'])}' style='display:inline' onsubmit=\"return confirm('Старая ссылка и код перестанут работать. Выпустить новую?')\"><input type='hidden' name='action' value='rotate'><button class='ghost' style='padding:3px 8px;font-size:12px'>Новая</button></form>"
                  f" <a href='{url_for('share_log', oid=o['id'])}' style='font-size:12px'>журнал</a></td></tr>")
        b += "</table></div>"
    else:
        b += "<p class='empty'>Ссылок для клиентов пока нет.</p>"
    b += "</div><div class='box'><h2>Ссылки на оплату</h2>"
    if pay_rows:
        b += ("<div class='wrap'><table><tr><th>Заказ</th><th>Состояние</th><th>Действует до</th>"
              "<th>Открытий</th><th>Сообщений «я оплатил»</th><th>Действия</th></tr>")
        for o, state, until, n_open, n_rep in pay_rows:
            b += (f"<tr><td><a href='{url_for('order', oid=o['id'])}#paybox-{o['id']}'>№{o['id']} {e(o['title'])}</a></td>"
                  f"<td><span class='st'>{STATE_LABEL.get(state, state)}</span></td><td class='mute'>{e(str(until))}</td>"
                  f"<td>{n_open}</td><td>{n_rep}</td><td>"
                  f"<form method='post' action='{url_for('order_pay_new', oid=o['id'])}' style='display:inline' onsubmit=\"return confirm('Старая ссылка на оплату перестанет работать. Выпустить новую?')\">"
                  f"<button class='ghost' style='padding:3px 8px;font-size:12px'>Новая ссылка</button></form></td></tr>")
        b += "</table></div>"
    else:
        b += "<p class='empty'>Ссылок на оплату пока нет.</p>"
    b += "</div><div class='box'><h2>Личные кабинеты клиентов</h2>"
    if portals:
        b += ("<div class='wrap'><table><tr><th>Клиент</th><th>Состояние</th><th>Действует до</th>"
              "<th>Открытий</th><th>Действия</th></tr>")
        for c, state, until, n_open in portals:
            b += (f"<tr><td><a href='{url_for('client', cid=c['id'])}'>{e(c['name'])}</a></td>"
                  f"<td><span class='st'>{STATE_LABEL.get(state, state)}</span></td><td class='mute'>{e(str(until))}</td>"
                  f"<td>{n_open}</td><td style='white-space:nowrap'>"
                  f"<form method='post' action='{url_for('portal_link_action', cid=c['id'])}' style='display:inline' onsubmit=\"return confirm('Старая ссылка кабинета перестанет работать. Выпустить новую?')\">"
                  f"<input type='hidden' name='action' value='rotate'><button class='ghost' style='padding:3px 8px;font-size:12px'>Новый токен</button></form> "
                  f"<form method='post' action='{url_for('portal_link_action', cid=c['id'])}' style='display:inline' onsubmit=\"return confirm('Отключить ссылку кабинета?')\">"
                  f"<input type='hidden' name='action' value='revoke'><button class='ghost' style='padding:3px 8px;font-size:12px'>Отключить</button></form></td></tr>")
        b += "</table></div>"
    else:
        b += "<p class='empty'>Личных кабинетов пока нет.</p>"
    b += "</div><div class='box'><h2>Журнал открытий (последние 100)</h2>"
    ACT = {"open": "открыта ссылка заказа", "download": "скачан файл", "pay_open": "открыта страница оплаты",
           "pay_report": "клиент сообщил об оплате", "portal_open": "открыт личный кабинет"}
    logs = db().execute("SELECT a.*, o.title otitle, c.name cname FROM share_access a "
                        "LEFT JOIN orders o ON o.id=a.order_id LEFT JOIN clients c ON c.portal_token=a.token "
                        "WHERE a.action NOT IN ('open','download') OR a.order_id IS NOT NULL ORDER BY a.id DESC LIMIT 100").fetchall()
    if logs:
        b += "<div class='wrap'><table><tr><th>Когда</th><th>Кто открыл (IP)</th><th>Что</th><th>Объект</th></tr>"
        for r in logs:
            obj = (f"заказ №{r['order_id']} {e(r['otitle'] or '')}" if r["order_id"] else
                   (f"кабинет: {e(r['cname'])}" if r["cname"] else "—"))
            b += (f"<tr><td class='mute' style='white-space:nowrap'>{e(r['at'] or '')}</td><td class='mute'>{e(r['ip'] or '')}</td>"
                  f"<td>{e(ACT.get(r['action'], r['action'] or ''))}</td><td>{obj}</td></tr>")
        b += "</table></div>"
    else:
        b += "<p class='empty'>Открытий пока не было.</p>"
    b += "</div>"
    return render("links", links_html=b)

# --- замечания клиента на макете ---
@app.route("/s/<token>/f/<int:fid>/raw")
def client_file_raw(token, fid):
    o = client_order_or_404(token)
    _, p = client_file_path(o, fid)
    return send_file(p)

@app.route("/s/<token>/annotate/<int:fid>", methods=["POST"])
def client_annotate(token, fid):
    o = client_order_or_404(token)
    f = db().execute("SELECT * FROM files WHERE id=? AND order_id=? AND kind='result'", (fid, o["id"])).fetchone() or abort(404)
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

def deadline_reminder_text():
    """Текст утреннего напоминания о сроках: просрочено, сегодня, завтра."""
    today = date.today(); tom = today + timedelta(days=1)
    names = {u["id"]: u["full_name"] for u in db().execute("SELECT id, full_name FROM users")}
    oo, ot, om, to, tt = [], [], [], [], []
    for o in db().execute("SELECT id,title,deadline,assignee_id FROM orders WHERE archived=0 AND status<>'Выполнен' AND deadline IS NOT NULL AND deadline<>'' ORDER BY deadline, id").fetchall():
        try: d = date.fromisoformat(o["deadline"])
        except (TypeError, ValueError): continue
        line = f"• Заказ №{o['id']} «{o['title']}»" + (f" — {names[o['assignee_id']]}" if o["assignee_id"] and names.get(o["assignee_id"]) else "")
        if d < today: oo.append(line + f" (срок {fmt_date(o['deadline'])})")
        elif d == today: ot.append(line)
        elif d == tom: om.append(line)
    for t in db().execute("SELECT t.id,t.title,t.due,t.order_id FROM tasks t JOIN orders o ON o.id=t.order_id "
                          "WHERE t.status NOT IN ('Выполнена','Отменена') AND o.archived=0 "
                          "AND t.due IS NOT NULL AND t.due<>'' ORDER BY t.due").fetchall():
        try: d = date.fromisoformat(t["due"])
        except (TypeError, ValueError): continue
        line = f"• Задача «{t['title']}» (заказ №{t['order_id']})"
        if d < today: tt.append(line + f" (срок {fmt_date(t['due'])})")
        elif d == today: to.append(line)
    if not (oo or tt or to or ot or om): return ""
    parts = []
    if oo or tt: parts.append("⚠ Просрочено:\n" + "\n".join(oo + tt))
    if ot or to: parts.append("⏰ Срок сегодня:\n" + "\n".join(ot + to))
    if om: parts.append("📅 Срок завтра:\n" + "\n".join(om))
    return f"Сроки на {today.strftime('%d.%m.%Y')}:\n" + "\n\n".join(parts)

def send_deadline_reminders(force=False):
    """Утреннее напоминание о сроках (время REMIND_TIME, по умолчанию 09:00) в Telegram/почту/Windows.
    Работает в фоне на компьютере, поэтому приходит и когда вкладка на телефоне закрыта."""
    today = date.today().isoformat()
    key = "deadline_reminded:" + today
    if not force:
        if str(cfg("REMIND_ON", "1")).strip() == "0": return False
        if kv_get(key, "") == "1": return False
        tm = (cfg("REMIND_TIME", "09:00") or "09:00").strip()
        if datetime.now().strftime("%H:%M") < tm: return False
    text = deadline_reminder_text()
    kv_set(key, "1")
    if not text: return False
    push(text)
    return True

def deadline_reminder_loop():
    time.sleep(20)
    while True:
        try:
            with app.app_context(): send_deadline_reminders()
        except Exception as e: log.warning("Напоминание о сроках: %s", e)
        time.sleep(60)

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
                if str(cfg("DIGEST_ENABLED", "0")).strip() == "1":
                    dtm = (cfg("DIGEST_TIME", "09:00") or "09:00").strip()
                    dk = "digest_sent:" + date.today().isoformat()
                    if datetime.now().strftime("%H:%M") >= dtm and kv_get(dk, "") != "1":
                        _ok, _errs = send_digest()
                        if _ok: kv_set(dk, "1")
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

QUOTE_STOPWORDS = {"нужен", "нужно", "нужна", "сделать", "заказ", "клиент", "также", "чтобы", "этого", "этот", "эта", "для", "под", "при", "или", "как", "что", "если", "можно", "надо", "будет", "свой", "свою", "свои", "прошу", "хочу", "хотим", "надо", "очень", "пожалуйста"}

def brief_keywords(text):
    """Значимые слова заявки для поиска похожих заказов и услуг."""
    out = set()
    for w in re.findall(r"[a-zа-яё0-9]+", str(text or "").lower()):
        if len(w) >= 4 and w not in QUOTE_STOPWORDS:
            out.add(w[:6])
    return out

QUOTE_DRAFT_TOOL = {"name": "save_quote_items", "description": "Черновик позиций коммерческого предложения",
    "input_schema": {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "qty": {"type": "number"}, "price": {"type": "number"}},
        "required": ["name", "qty", "price"]}}, "comment": {"type": "string"}},
        "required": ["items"]}}

def ai_quote_items(o):
    """Черновик позиций через Claude по описанию заказа и списку услуг. -> список (имя, кол-во, цена)."""
    services = db().execute("SELECT name, price, unit FROM services WHERE active=1 ORDER BY id").fetchall()
    svc = "; ".join(f"{s['name']} — {float(s['price'] or 0):.0f} ₽/{s['unit'] or 'шт'}" for s in services) or "нет"
    text = (f"Заявка: {o['title']}\nОписание: {o['description'] or '(пусто)'}\n\nПрайс-лист услуг студии: {svc}\n\n"
            "Составь черновик позиций КП для этого заказа: только работы, которые нужны по описанию; цены бери из прайса, "
            "если подходящей услуги нет — предложи разумную цену 0. Кол-во — число. Не добавляй лишнего. Верни вызов инструмента.")
    res, _ = claude_call("Ты — менеджер дизайн-студии. Составляешь смету по заявке клиента. Пиши по-русски.",
                         [{"type": "text", "text": text}], QUOTE_DRAFT_TOOL, 1500, timeout=90)
    out = []
    for it in (res.get("items") or [])[:30]:
        name = str(it.get("name") or "").strip()[:200]
        if not name: continue
        try: qty = max(0.01, float(it.get("qty") or 1))
        except (TypeError, ValueError): qty = 1.0
        try: price = max(0.0, float(it.get("price") or 0))
        except (TypeError, ValueError): price = 0.0
        out.append((name, round(qty, 2), round(price, 2)))
    return out

def draft_quote_from_brief(o, use_ai=False):
    """Черновик КП по брифу: похожие прошлые заказы + совпадения с услугами (и ИИ по желанию). -> (позиции, источник)."""
    if use_ai and agent_key():
        try:
            items = ai_quote_items(o)
            if items: return items, "ИИ по описанию заявки"
        except Exception as e:
            log.info("ИИ-черновик КП не удался: %s", e)
    words = brief_keywords(f"{o['title']} {o['description'] or ''}")
    proposals, source = [], ""
    best, best_score = None, 0
    for r in db().execute("SELECT o.id, o.title, o.description FROM orders o WHERE o.id<>? AND EXISTS "
                          "(SELECT 1 FROM quote_items q WHERE q.order_id=o.id) ORDER BY o.id DESC LIMIT 300", (o["id"],)).fetchall():
        score = len(words & brief_keywords(f"{r['title']} {r['description'] or ''}"))
        if score > best_score: best_score, best = score, r
    if best and best_score >= 1:
        for it in db().execute("SELECT name, qty, price FROM quote_items WHERE order_id=? ORDER BY id", (best["id"],)).fetchall():
            proposals.append((it["name"], float(it["qty"] or 1), float(it["price"] or 0)))
        source = f"похожий заказ №{best['id']} «{best['title']}»"
    have = {p[0].strip().lower() for p in proposals}
    for s in db().execute("SELECT * FROM services WHERE active=1 ORDER BY id").fetchall():
        sw = brief_keywords(s["name"])
        if sw and (sw & words) and s["name"].strip().lower() not in have:
            proposals.append((s["name"], 1.0, float(s["price"] or 0)))
            have.add(s["name"].strip().lower())
            if not source: source = "совпадения с услугами"
    return proposals, source or "совпадения с услугами"

@app.route("/order/<int:oid>/quote/from_brief", methods=["POST"])
@manager_only
def quote_from_brief(oid):
    o = get_order(oid)
    if o["archived"]:
        flash("Заказ в архиве. Сначала восстановите его.")
        return redirect(url_for("quote_page", oid=oid))
    use_ai = bool(request.form.get("ai"))
    if use_ai and not agent_key():
        flash("ИИ-агент не подключён: черновик собран без ИИ")
        use_ai = False
    items, source = draft_quote_from_brief(o, use_ai)
    if not items:
        flash("Не удалось подобрать позиции: в заявке мало слов для совпадений, а в прошлых КП и услугах ничего не нашлось")
        return redirect(url_for("quote_page", oid=oid))
    if request.form.get("replace"):
        db().execute("DELETE FROM quote_items WHERE order_id=?", (oid,))
    existing = {r["name"].strip().lower() for r in db().execute("SELECT name FROM quote_items WHERE order_id=?", (oid,)).fetchall()}
    added = 0
    for name, qty, price in items:
        if name.strip().lower() in existing: continue
        db().execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)", (oid, name, qty, price))
        existing.add(name.strip().lower()); added += 1
    db().commit(); touch(oid)
    audit("quote_draft", "order", oid, note=f"{source}: добавлено {added}")
    flash(f"Черновик КП ({source}): добавлено позиций — {added}. Проверьте цены и количество.")
    return redirect(url_for("quote_page", oid=oid))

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
             "<button style='flex:none'>Добавить позицию</button></form>")
    body += (f"<form method='post' action='{url_for('quote_from_brief', oid=oid)}' style='margin-top:10px;display:flex;gap:8px;flex-wrap:wrap;align-items:center'>"
             "<button class='ghost' style='color:var(--ink);margin:0'>📝 Черновик КП по заявке</button>"
             "<label class='chk' style='margin:0'><input type='checkbox' name='replace'> заменить позиции</label>"
             + ("<label class='chk' style='margin:0'><input type='checkbox' name='ai'> уточнить через ИИ</label>" if agent_key() else "")
             + "<span class='mute' style='font-size:12px'>берёт позиции из похожих заказов и услуг по словам заявки</span></form></div>")
    body += ("<div class='box'><h2>Настройки документа</h2>"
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
    revs = db().execute("SELECT * FROM quote_revisions WHERE order_id=? ORDER BY id DESC LIMIT 50", (oid,)).fetchall()
    body += ("<div class='grid one'><div class='box' id='revisions'><h2>Версии КП</h2>"
             "<p class='mute'>Сохраните снимок перед изменениями — потом можно сравнить позиции и сумму.</p>"
             f"<form method='post' action='{url_for('quote_revision_save', oid=oid)}' class='row'>"
             "<input name='note' placeholder='Комментарий к версии (необязательно)'><button style='flex:none'>Сохранить версию</button></form>")
    if revs:
        body += "<div class='wrap'><table><tr><th>№</th><th>Когда</th><th>Кто</th><th>Тип</th><th>Итого</th><th>Примечание</th><th></th></tr>"
        for r in revs:
            body += (f"<tr><td>{r['id']}</td><td class='mute'>{_html.escape((r['at'] or '')[:16])}</td>"
                     f"<td class='mute'>{_html.escape(r['who'] or '')}</td><td>{_html.escape(r['kind'] or 'КП')}</td>"
                     f"<td>{money(r['total'] or 0)}</td><td class='mute'>{_html.escape(r['note'] or '')}</td>"
                     f"<td><a href='{url_for('quote_revision_view', oid=oid, rid=r['id'])}'>Сравнить с текущим</a></td></tr>")
        body += "</table></div>"
    else:
        body += "<p class='empty'>Сохранённых версий пока нет.</p>"
    body += "</div></div>"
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
def portal_token_days():
    try: days = int(cfg("PORTAL_LINK_DAYS", "180"))
    except (TypeError, ValueError): days = 180
    return days if days >= 1 else 180

def portal_until(c):
    at = _parse_iso((c["portal_token_at"] if "portal_token_at" in c.keys() else "") or "")
    if at is None: return None
    return (at + timedelta(days=portal_token_days())).date()

def portal_state(c):
    """Состояние ссылки личного кабинета: none / ok / expired."""
    if not str(c["portal_token"] or ""): return "none"
    until = portal_until(c)
    if until and until < date.today(): return "expired"
    return "ok"

_PUBLIC_BASE_CACHE = {"url": "", "at": 0.0}

def public_base():
    """Адрес программы для ссылок клиенту (с телефона и из интернета).

    Если страницу открыли на компьютере (127.0.0.1), берём адрес HTTPS-туннеля,
    иначе ссылка у клиента не откроется. Если туннель не включён — текущий адрес."""
    host = (request.host or "").split(":")[0].lower()
    if host in ("127.0.0.1", "localhost") and not app.config.get("TESTING"):
        with _TUNNEL_LOCK:
            proc, url = _TUNNEL["proc"], _TUNNEL["url"]
        if proc is not None and proc.poll() is None and url:
            return url.rstrip("/")
        now = time.time()
        if _PUBLIC_BASE_CACHE["url"] and now - _PUBLIC_BASE_CACHE["at"] < 60:
            return _PUBLIC_BASE_CACHE["url"]
        d = tunnel_file_read()
        if d and _tunnel_url_ok_bg(d["url"], 3):
            _PUBLIC_BASE_CACHE.update(url=d["url"].rstrip("/"), at=now)
            return _PUBLIC_BASE_CACHE["url"]
    return request.url_root.rstrip("/")

def ensure_portal_token(cid, refresh=False):
    c = get_client(cid)
    tok = c["portal_token"]
    if refresh or not tok:
        tok = secrets.token_urlsafe(16)
        db().execute("UPDATE clients SET portal_token=?, portal_token_at=? WHERE id=?", (tok, iso_now(), cid))
        db().commit()
    elif not (c["portal_token_at"] if "portal_token_at" in c.keys() else ""):
        db().execute("UPDATE clients SET portal_token_at=? WHERE id=?", (iso_now(), cid)); db().commit()
    return tok

PORTAL_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

def _new_portal_code(prefix=""):
    """Уникальный код входа в кабинет (без похожих букв и цифр)."""
    for _ in range(30):
        code = prefix + "".join(secrets.choice(PORTAL_CODE_ALPHABET) for _ in range(6))
        if not db().execute("SELECT 1 FROM clients WHERE portal_code=?", (code,)).fetchone() and \
           not db().execute("SELECT 1 FROM portal_users WHERE code=?", (code,)).fetchone():
            return code
    return prefix + secrets.token_hex(4).upper()

def ensure_portal_code(cid):
    """Постоянный код входа клиента: работает, даже когда срок ссылки истёк."""
    c = get_client(cid)
    if c["portal_code"]: return c["portal_code"]
    code = _new_portal_code()
    db().execute("UPDATE clients SET portal_code=? WHERE id=?", (code, cid)); db().commit()
    return code

def portal_session():
    p = session.get("portal")
    if isinstance(p, dict) and p.get("cid"): return p
    return None

def portal_session_client():
    p = portal_session()
    if not p: return None
    return db().execute("SELECT * FROM clients WHERE id=?", (p["cid"],)).fetchone()

def portal_actor(c):
    """Имя того, кто сейчас в кабинете: клиент или его сотрудник."""
    p = portal_session()
    if p and p.get("cid") == c["id"]:
        return p.get("name") or c["name"] or "Клиент"
    return c["name"] or "Клиент"

def portal_allowed(c):
    """Доступ к кабинету: ссылка действует или клиент вошёл по постоянному коду."""
    if portal_state(c) != "expired": return True
    p = portal_session()
    if not p or p.get("cid") != c["id"]: return False
    if not p.get("uid"): return True
    return bool(db().execute("SELECT 1 FROM portal_users WHERE id=? AND client_id=? AND active=1",
                             (p["uid"], c["id"])).fetchone())

def portal_code_login(code):
    """Ищет клиента или сотрудника клиента по коду входа."""
    code = (code or "").strip().upper().replace(" ", "")
    if not code: return None
    row = db().execute("SELECT id, name FROM clients WHERE portal_code=?", (code,)).fetchone()
    if row: return {"cid": row["id"], "uid": 0, "name": row["name"] or "Клиент", "role": ""}
    u = db().execute("SELECT * FROM portal_users WHERE code=? AND active=1", (code,)).fetchone()
    if not u: return None
    c = db().execute("SELECT * FROM clients WHERE id=?", (u["client_id"],)).fetchone()
    if not c: return None
    return {"cid": c["id"], "uid": u["id"], "name": u["name"] or c["name"] or "Клиент",
            "role": u["role"] or ""}

@app.route("/c", methods=["GET", "POST"])
def client_portal_login():
    """Вход в кабинет по постоянному коду: без истекающей ссылки."""
    if request.method == "GET":
        c = portal_session_client()
        if c: return redirect(url_for("client_portal", token=ensure_portal_token(c["id"])))
    err, code = "", ""
    if request.method == "POST":
        code = (request.form.get("code") or "").strip()
        if not rate_limit("portal_login", 12, 600):
            err = "Слишком много попыток. Попробуйте через несколько минут."
        else:
            rec = portal_code_login(code)
            if rec:
                session["portal"] = {"cid": rec["cid"], "uid": rec["uid"], "name": rec["name"]}
                session.permanent = True
                portal_log(get_client(rec["cid"]), "portal_login")
                return redirect(url_for("client_portal", token=ensure_portal_token(rec["cid"])))
            err = "Код не подходит. Проверьте код или попросите студию прислать новый."
    studio = company_info().get("name") or "Студия"
    contacts = portal_contacts()
    body = (f"<p><b>{_html.escape(studio)}</b> · личный кабинет</p>"
            f"<p>Введите код входа, который вам прислала студия. Код не истекает.</p>"
            + (f"<p style='color:#b91c1c'>{_html.escape(err)}</p>" if err else "")
            + f"<form method='post' action='{url_for('client_portal_login')}'>"
              f"<label>Код входа</label><input name='code' value='{_html.escape(code)}' "
              "autocomplete='one-time-code' autocapitalize='characters' required>"
              "<button>Войти</button></form>"
            + (f"<p class='mute' style='text-align:center'>Нет кода? Свяжитесь со студией: {_html.escape(contacts)}</p>" if contacts else "")
            + "<p class='mute' style='text-align:center'>Если вы открывали ссылку из письма, просто пользуйтесь ей — вход по коду нужен, когда ссылка потерялась.</p>")
    css = "body{max-width:480px}label{display:block;margin:12px 0 4px;color:#64748b;font-size:14px}input,button{width:100%;padding:10px;box-sizing:border-box;font:inherit}button{margin-top:14px;background:#0f766e;color:#fff;border:0;border-radius:8px;cursor:pointer;font-weight:600}form{margin:14px 0}"
    return simple_page("Вход в личный кабинет", body, css)

@app.route("/c/logout", methods=["POST"])
def client_portal_logout():
    session.pop("portal", None)
    return redirect(url_for("client_portal_login"))

@app.route("/client/<int:cid>/portal", methods=["POST"])
@manager_only
def client_portal_create(cid):
    """Кнопка «Обновить ссылку»: старая ссылка ломается, новая действует portal_token_days дней."""
    get_client(cid)
    ensure_portal_token(cid, refresh=True)
    audit("portal_new", "client", cid, note="выпущена новая ссылка кабинета")
    flash("Ссылка кабинета обновлена. Старая ссылка больше не действует.")
    return redirect(url_for("client", cid=cid, portal=1))

@app.route("/client/<int:cid>/portal/code", methods=["POST"])
@manager_only
def client_portal_code(cid):
    """Новый постоянный код входа в кабинет (старый перестаёт работать)."""
    get_client(cid)
    code = _new_portal_code()
    db().execute("UPDATE clients SET portal_code=? WHERE id=?", (code, cid)); db().commit()
    audit("portal_code", "client", cid, note="новый код входа в кабинет")
    flash("Код входа в кабинет обновлён. Старый код больше не действует.")
    return redirect(url_for("client", cid=cid, portal=1))

@app.route("/client/<int:cid>/portal/users/add", methods=["POST"])
@manager_only
def client_portal_user_add(cid):
    """Дополнительный пользователь кабинета клиента (сотрудник компании)."""
    get_client(cid)
    name = (request.form.get("name") or "").strip()[:100]
    role = (request.form.get("role") or "").strip()[:100]
    if not name:
        flash("Укажите имя сотрудника клиента")
        return redirect(url_for("client", cid=cid, portal=1))
    code = _new_portal_code("U")
    db().execute("INSERT INTO portal_users(client_id,name,role,code,created,active) VALUES(?,?,?,?,?,1)",
                 (cid, name, role, code, iso_now())); db().commit()
    audit("portal_user_add", "client", cid, note=f"{name} ({role})")
    flash(f"Доступ для «{name}» создан. Код входа: {code}")
    return redirect(url_for("client", cid=cid, portal=1))

@app.route("/client/<int:cid>/portal/users/<int:uid>/delete", methods=["POST"])
@manager_only
def client_portal_user_delete(cid, uid):
    get_client(cid)
    db().execute("DELETE FROM portal_users WHERE id=? AND client_id=?", (uid, cid)); db().commit()
    audit("portal_user_del", "client", cid, note=f"доступ №{uid} удалён")
    flash("Доступ сотрудника удалён")
    return redirect(url_for("client", cid=cid, portal=1))

@app.route("/client/<int:cid>/portal/qr.png")
@manager_only
def client_portal_qr(cid):
    """QR-код ссылки кабинета, чтобы клиент открыл программу на телефоне."""
    get_client(cid)
    tok = ensure_portal_token(cid)
    data = qr_png(public_base() + url_for("client_portal", token=tok))
    if not data: abort(404)
    resp = send_file(io.BytesIO(data), mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp

# --- личный кабинет клиента: веб-программа для телефона и компьютера ---
PORTAL_CSS = """
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;color:#0f172a;background:#f1f5f4;line-height:1.5}
a{color:#0f766e}
.p-shell{max-width:860px;margin:0 auto;padding:0 14px 40px}
.p-top{background:#0f766e;color:#fff;padding:16px 0 18px;margin-bottom:14px}
.p-top .p-shell{display:flex;flex-wrap:wrap;gap:8px;align-items:baseline;justify-content:space-between}
.p-top h1{font-size:20px;margin:0;color:#fff}
.p-sub{font-size:13px;opacity:.9}
.p-sub a{color:#fff}
.p-card{background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:14px 16px;margin:12px 0;box-shadow:0 1px 2px rgba(15,23,42,.04)}
.p-order h2{font-size:17px;margin:0 0 4px}
.p-meta{color:#64748b;font-size:13px;margin:2px 0}
.p-badge{display:inline-block;font-size:12px;padding:2px 10px;border-radius:999px;background:#e8f0ed;color:#0f766e;white-space:nowrap}
.p-badge.done{background:#dcfce7;color:#166534}
.p-badge.pending{background:#fef3c7;color:#92400e}
.p-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}
.p-btn{display:inline-flex;align-items:center;justify-content:center;min-height:40px;padding:8px 16px;border:0;border-radius:10px;background:#0f766e;color:#fff;font:inherit;font-weight:600;text-decoration:none;cursor:pointer}
.p-btn.ghost{background:#fff;color:#0f766e;border:1px solid #99c7bf}
.p-btn.small{min-height:34px;padding:5px 12px;font-size:13px}
.p-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px;margin-top:10px}
.p-stat{background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:8px 10px}
.p-stat span{display:block;color:#64748b;font-size:12px}
.p-stat b{font-size:16px}
.p-summary{display:flex;flex-wrap:wrap;gap:12px}
.p-summary div{flex:1 1 120px}
.p-summary span{display:block;color:#64748b;font-size:12px}
.p-summary b{font-size:17px}
.p-file{border-top:1px solid #e2e8f0;padding:12px 0}
.p-file:first-of-type{border-top:0;padding-top:2px}
.p-fname{font-weight:600;color:#0f766e;text-decoration:none;word-break:break-word}
.p-preview{position:relative;display:inline-block;max-width:100%;cursor:crosshair}
.p-preview img{max-width:100%;max-height:420px;display:block;border-radius:10px;border:1px solid #e2e8f0;margin-top:8px}
.p-dot{position:absolute;width:24px;height:24px;border-radius:50%;background:#b4472f;color:#fff;font-size:12px;display:flex;align-items:center;justify-content:center;transform:translate(-50%,-50%);box-shadow:0 0 0 2px #fff}
.p-note{font-size:13px;background:#fdf3f0;border-left:3px solid #b4472f;padding:6px 9px;margin:6px 0;border-radius:4px}
.p-chat{max-height:380px;overflow-y:auto;display:flex;flex-direction:column;gap:6px}
.p-msg{padding:7px 11px;border-radius:11px;max-width:88%;font-size:14px;white-space:pre-wrap;word-break:break-word}
.p-msg.manager{background:#e0f2f1;align-self:flex-start}
.p-msg.client{background:#0f766e;color:#fff;align-self:flex-end}
.p-msg .p-meta{font-size:11px;margin-bottom:2px}
.p-msg.client .p-meta{color:#d1fae5}
.p-noteform{margin:8px 0 0}
input,textarea{width:100%;padding:9px 10px;border:1px solid #cbd5e1;border-radius:8px;font:inherit;background:#fff}
textarea{resize:vertical}
.p-form-row{display:flex;flex-wrap:wrap;gap:8px;align-items:flex-end}
.p-form-row input{flex:1 1 180px}
.p-empty{color:#64748b;text-align:center;padding:18px 8px}
.p-foot{color:#64748b;font-size:12px;text-align:center;margin-top:22px}
.p-bar{height:8px;background:#e2e8f0;border-radius:999px;overflow:hidden;margin:8px 0}
.p-bar i{display:block;height:100%;background:#0f766e}
.p-steps{list-style:none;margin:8px 0 0;padding:0;font-size:13px}
.p-steps li{display:flex;gap:8px;align-items:baseline;padding:3px 0;color:#64748b}
.p-steps li.done{color:#166534}
.p-steps .c{width:16px;flex:0 0 16px;text-align:center}
.p-hint{background:#f0fdfa;border:1px solid #99c7bf;border-radius:10px;padding:8px 10px;font-size:13px;margin:8px 0 0}
.p-stars{display:flex;gap:6px;flex-wrap:wrap}
.p-stars label{display:inline-flex;align-items:center;gap:4px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:4px 10px;cursor:pointer}
.p-top .p-btn.ghost{background:#fff;color:#0f766e;min-height:0;padding:2px 8px;font-size:12px;font-weight:600}
@media(min-width:700px){.p-top h1{font-size:23px}}
@media print{.p-btn,.p-form-row,.p-noteform,.p-no-print{display:none!important}body{background:#fff}}
"""

PORTAL_HOME_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0f766e">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="{{ studio }}">
<link rel="icon" href="/icon-192.png">
<link rel="apple-touch-icon" href="/icon-192.png">
<link rel="manifest" href="{{ url_for('client_portal_manifest', token=token) }}">
<title>{{ studio }} — Личный кабинет</title><style>{{ css|safe }}</style></head><body>
<header class="p-top"><div class="p-shell"><h1>{{ studio }}</h1><span class="p-sub">Личный кабинет · {{ actor }}{% if logged_in %} <form method="post" action="{{ url_for('client_portal_logout') }}" style="display:inline;margin:0"><button class="p-btn small ghost">Выйти</button></form>{% else %} · <a href="{{ url_for('client_portal_login') }}">Вход по коду</a>{% endif %}</span></div></header>
<div class="p-shell">
{% for m in get_flashed_messages() %}<div class="p-card" style="background:#fff7ed;border-color:#fed7aa">{{ m }}</div>{% endfor %}
<div class="p-card p-no-print" style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;justify-content:space-between">
  <span class="p-meta" style="margin:0">Уведомления в кабинете: напомним о новых работах и оплате.</span>
  <button class="p-btn small ghost" type="button" id="p-notify">🔔 Включить уведомления</button>
</div>
{% if cards %}
<div class="p-card p-summary">
  <div><span>Заказов</span><b>{{ cards|length }}</b></div>
  <div><span>Сумма</span><b>{{ total|money }}</b></div>
  <div><span>Оплачено</span><b>{{ paid|money }}</b></div>
  <div><span>Остаток</span><b style="color:{{ '#b91c1c' if debt > 0 else '#166534' }}">{{ debt|money }}</b></div>
</div>
{% for o in cards %}
<div class="p-card p-order">
  <h2>№{{ o.id }} · {{ o.title }}</h2>
  <p class="p-meta">Статус: <span class="p-badge {{ 'done' if o.status == 'Выполнен' else ('pending' if o.status == 'На проверке' else '') }}">{{ o.status }}</span>{% if o.deadline %} · Срок: {{ o.deadline|ru_date }}{% endif %}</p>
  <div class="p-grid">
    <div class="p-stat"><span>Стоимость</span><b>{{ o.amount|money }}</b></div>
    <div class="p-stat"><span>Оплачено</span><b>{{ o.paid|money }}</b></div>
    <div class="p-stat"><span>Остаток</span><b>{{ o.debt|money }}</b></div>
  </div>
  <p class="p-meta" style="margin-top:8px">Готовые работы: {{ o.results }}{% if o.pending %} · <span class="p-badge pending">Ждут вашего одобрения: {{ o.pending }}</span>{% endif %} · Сообщений: {{ o.msgs }}{% if o.last_msg %} · {{ o.last_msg }}{% endif %}</p>
  <div class="p-row">
    <a class="p-btn" href="{{ url_for('portal_order', token=token, oid=o.id) }}">Открыть заказ</a>
    {% if o.debt > 0 %}<a class="p-btn ghost" href="{{ url_for('portal_pay', token=token, oid=o.id) }}">Оплатить</a>{% endif %}
  </div>
</div>
{% endfor %}
{% if recent %}
<div class="p-card"><h2 style="font-size:17px;margin:0 0 6px">Последние сообщения</h2>
{% for m in recent %}<p class="p-meta" style="margin:8px 0"><b>{{ m.author_name or ('Студия' if m.author_type != 'client' else c.name) }}</b> · {{ m.created }} · заказ <a href="{{ url_for('portal_order', token=token, oid=m.order_id) }}#chat">№{{ m.order_id }} {{ m.otitle }}</a><br>{{ m.text|truncate(240) }}</p>{% endfor %}
</div>
{% endif %}
{% else %}
<div class="p-card"><p class="p-empty">Заказов пока нет.</p>
{% if contacts %}<p class="p-meta" style="text-align:center">Свяжитесь со студией: {{ contacts }}</p>{% endif %}</div>
{% endif %}
<p class="p-foot">{{ studio }}{% if contacts %} · {{ contacts }}{% endif %}<br>
{% if logged_in %}Вы вошли по постоянному коду. Код не истекает. Не передавайте его третьим лицам.{% else %}Ссылка действует до {{ until_txt }}. Не передавайте её третьим лицам.{% endif %}</p>
<div class="p-card p-no-print" id="p-install-box" style="text-align:center" hidden>
  <button class="p-btn" type="button" id="p-install" hidden>Установить на телефон</button>
  <p class="p-meta" id="p-ios-hint" style="margin:6px 0 0" hidden>Чтобы установить программу на iPhone: нажмите «Поделиться» → «На экран „Домой“».</p>
</div>
</div>
<script>
(function(){
  var box=document.getElementById('p-install-box'), btn=document.getElementById('p-install'),
      hint=document.getElementById('p-ios-hint'), deferred=null;
  var standalone = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || window.navigator.standalone;
  window.addEventListener('beforeinstallprompt', function(e){ e.preventDefault(); deferred=e; if(box) box.hidden=false; if(btn) btn.hidden=false; });
  if(btn) btn.addEventListener('click', function(){ if(!deferred) return; deferred.prompt(); deferred.userChoice.then(function(){ deferred=null; btn.hidden=true; }); });
  window.addEventListener('appinstalled', function(){ if(btn) btn.hidden=true; if(box) box.hidden=true; });
  if(!standalone && /iphone|ipad|ipod/i.test(navigator.userAgent) && hint){ if(box) box.hidden=false; hint.hidden=false; }
  if('serviceWorker' in navigator){ navigator.serviceWorker.register({{ sw_url|tojson }}, {scope: {{ sw_scope|tojson }}}).catch(function(){}); }
  setInterval(function(){ if(document.visibilityState !== 'visible') return; location.reload(); }, 60000);
  (function(){
    var key={{ notify_key|tojson }}, text={{ notify_text|tojson }}, studio={{ studio|tojson }};
    var nbtn=document.getElementById('p-notify');
    function upd(){ if(!nbtn)return; if(!('Notification' in window)){ nbtn.hidden=true; return; }
      nbtn.textContent = Notification.permission==='granted' ? '🔔 Уведомления включены' : '🔔 Включить уведомления'; }
    function check(){
      if(!('Notification' in window) || Notification.permission!=='granted') return;
      var old=null; try{ old=localStorage.getItem('p-notify-key'); }catch(e){}
      try{ localStorage.setItem('p-notify-key', key); }catch(e){}
      if(old!==null && old!==key){
        try{ new Notification(studio, {body: text, icon: '/icon-192.png', tag: 'portal-'+key}); }catch(e){}
      }
    }
    upd();
    if(nbtn) nbtn.addEventListener('click', function(){
      if(!('Notification' in window)) return;
      if(Notification.permission==='denied'){ alert('Уведомления запрещены в настройках браузера'); return; }
      Notification.requestPermission().then(function(){ upd(); check(); });
    });
    check();
  })();
})();
</script>
</body></html>"""

PORTAL_ORDER_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0f766e">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="{{ studio }}">
<link rel="icon" href="/icon-192.png">
<link rel="apple-touch-icon" href="/icon-192.png">
<link rel="manifest" href="{{ url_for('client_portal_manifest', token=token) }}">
<title>Заказ №{{ o.id }} — {{ studio }}</title><style>{{ css|safe }}</style></head><body>
<header class="p-top"><div class="p-shell"><h1>Заказ №{{ o.id }}</h1><span class="p-sub"><a href="{{ url_for('client_portal', token=token) }}">← В личный кабинет</a></span></div></header>
<div class="p-shell">
{% for m in get_flashed_messages() %}<div class="p-card" style="background:#fff7ed;border-color:#fed7aa">{{ m }}</div>{% endfor %}
<div class="p-card">
  <h2 style="font-size:19px;margin:0 0 4px">{{ o.title }}</h2>
  <p class="p-meta">Статус: <span class="p-badge {{ 'done' if o.status == 'Выполнен' else ('pending' if o.status == 'На проверке' else '') }}">{{ o.status }}</span>{% if o.deadline %} · Срок: {{ o.deadline|ru_date }}{% endif %}{% if o.created %} · Создан: {{ o.created }}{% endif %}</p>
  {% if o.description %}<p style="white-space:pre-wrap;margin:8px 0 0">{{ o.description }}</p>{% endif %}
</div>
<div class="p-card"><h2 style="font-size:17px;margin:0 0 6px">Этапы заказа</h2>
  <div class="p-bar"><i style="width:{{ progress_pct }}%"></i></div>
  <p class="p-meta" style="margin:0">Готово: {{ progress_pct }}% · Следующий шаг: <b>{{ next_step }}</b></p>
  <ul class="p-steps">{% for s in steps %}<li class="{{ 'done' if s.done }}"><span class="c">{{ '✓' if s.done else '○' }}</span><span><b>{{ s.title }}</b>{% if s.at %} <span class="p-meta">· {{ s.at }}</span>{% endif %}</span></li>{% endfor %}</ul>
</div>
<div class="p-card"><h2 style="font-size:17px;margin:0 0 6px">Оплата</h2>
  <div class="p-summary">
    <div><span>Стоимость</span><b>{{ amount|money }}</b></div>
    <div><span>Оплачено</span><b>{{ paid|money }}</b></div>
    <div><span>Остаток</span><b style="color:{{ '#b91c1c' if debt > 0 else '#166534' }}">{{ debt|money }}</b></div>
  </div>
  {% if debt > 0 %}<div class="p-row"><a class="p-btn" href="{{ url_for('portal_pay', token=token, oid=o.id) }}">Оплатить {{ debt|money }}</a></div>
  <p class="p-meta" style="margin-top:6px">Оплата картой через ЮKassa или по ссылке студии.</p>
  <details style="margin-top:8px"><summary class="p-meta" style="cursor:pointer">Оплатить часть суммы или частями</summary>
    <form method="get" action="{{ url_for('portal_pay', token=token, oid=o.id) }}" class="p-form-row" style="margin-top:8px">
      <input name="amount" type="number" min="1" max="{{ '%.2f'|format(debt) }}" step="0.01" placeholder="Своя сумма, ₽" inputmode="decimal" required>
      <button class="p-btn small" type="submit">Оплатить часть</button>
    </form>
    <form method="post" action="{{ url_for('portal_installment', token=token, oid=o.id) }}" style="margin-top:10px">
      <div class="p-form-row"><input name="text" placeholder="Например: удобно двумя платежами" maxlength="1000"><button class="p-btn small ghost" type="submit">Оплата частями</button></div>
    </form>
    <p class="p-meta" style="margin:4px 0 0">Можно внести любую сумму до остатка. Для оплаты частями студия согласует график.</p>
  </details>{% elif amount > 0 %}<p class="p-meta" style="margin-top:8px;color:#166534">Заказ оплачен. Спасибо!</p>{% endif %}
  {% if payments %}<div style="margin-top:10px"><p class="p-meta" style="margin:0 0 4px">Поступления:</p>
  {% for p in payments %}<p class="p-meta" style="margin:2px 0">{{ p.created }} — {{ p.amount|money }}</p>{% endfor %}</div>{% endif %}
</div>
{% if quote_items %}
<div class="p-card" id="quote"><h2 style="font-size:17px;margin:0 0 6px">Состав работ (КП)</h2>
  {% for q in quote_items %}<p class="p-meta" style="display:flex;justify-content:space-between;gap:10px;margin:4px 0"><span>{{ q.name }}{% if q.qty_text %} × {{ q.qty_text }}{% endif %}</span><b style="white-space:nowrap;color:#0f172a">{{ q.sum|money }}</b></p>{% endfor %}
  <p class="p-meta" style="border-top:1px solid #e2e8f0;padding-top:6px;margin-top:8px">Итого: <b style="color:#0f172a">{{ quote_total|money }}</b>{% if quote_disc %} · скидка {{ quote_disc|round(2) }}%{% endif %}</p>
  {% if quote_approved and not quote_changed %}<p class="p-meta" style="margin:8px 0 0;color:#166534">✓ Состав и сумма согласованы{% if o.quote_client_at %} · {{ o.quote_client_at[:16] }}{% endif %}</p>
  {% elif quote_changed %}<p class="p-hint">Состав работ изменился. Посмотрите новую сумму и согласуйте заново.</p>
  {% elif quote_client_note %}<p class="p-hint">Вы просили изменить: {{ quote_client_note }}. Студия обновит состав работ.</p>{% endif %}
  {% if not (quote_approved and not quote_changed) %}
  <div class="p-row"><form method="post" action="{{ url_for('portal_quote_approve', token=token, oid=o.id) }}"><button class="p-btn small">✓ Согласовать состав и сумму</button></form></div>
  <details style="margin-top:8px"><summary class="p-meta" style="cursor:pointer">Нужны правки в составе работ</summary>
    <form method="post" action="{{ url_for('portal_quote_revise', token=token, oid=o.id) }}" class="p-form-row" style="margin-top:8px">
      <input name="note" placeholder="Что изменить или добавить" required maxlength="1000"><button class="p-btn small ghost" type="submit">Отправить</button>
    </form>
  </details>{% endif %}
</div>
{% endif %}
<div class="p-row" style="margin:18px 6px 0;justify-content:space-between" id="files"><h2 style="font-size:17px;margin:0">Готовые работы{% if pending_n %} <span class="p-badge pending">ждут вашего решения: {{ pending_n }}</span>{% endif %}</h2>
{% if results %}<div class="p-row" style="margin:0"><a class="p-btn small ghost" href="{{ url_for('portal_files_zip', token=token, oid=o.id) }}">⬇ Скачать всё архивом</a></div>{% endif %}</div>
{% if pending_n > 1 %}<div class="p-card" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;justify-content:space-between"><span class="p-meta" style="margin:0">Ждут вашего решения работ: {{ pending_n }}</span><form method="post" action="{{ url_for('portal_approve_all', token=token, oid=o.id) }}" onsubmit="return confirm('Одобрить все работы, ждущие решения?')"><button class="p-btn small">✓ Одобрить все работы</button></form></div>{% endif %}
{% if results %}
<div class="p-card">
{% for f in results %}{% set ap = f.approval or 'pending' %}{% set is_img = f.name.lower().endswith(('.jpg','.jpeg','.png','.webp','.gif','.bmp')) %}
<div class="p-file" id="file-{{ f.id }}">
  <a class="p-fname" href="{{ url_for('portal_file', token=token, oid=o.id, fid=f.id) }}">{{ f.name }}</a>
  <span class="p-meta">({{ (f.size or 0)//1024 }} КБ)</span>
  <span class="p-badge {{ 'pending' if ap == 'pending' else ('done' if ap == 'approved' else '') }}" style="{{ 'background:#fee2e2;color:#991b1b' if ap == 'rejected' }}">{{ 'На проверке' if ap == 'pending' else ('Одобрено' if ap == 'approved' else 'Отклонено') }}</span>
  {% if ap == 'pending' and not o.archived %}
  <div class="p-row">
    <form method="post" action="{{ url_for('portal_file_approve', token=token, oid=o.id, fid=f.id) }}"><button class="p-btn small">✓ Одобрить</button></form>
    <form method="post" action="{{ url_for('portal_file_reject', token=token, oid=o.id, fid=f.id) }}" onsubmit="return confirm('Отклонить файл? Напишите, что поправить, в замечании или в чате.')"><button class="p-btn small ghost">✗ Отклонить</button></form>
  </div>{% endif %}
  {% if versions.get(f.id) %}<details style="margin:6px 0 0"><summary class="p-meta" style="cursor:pointer">История версий ({{ versions.get(f.id)|length }})</summary>
    {% for v in versions.get(f.id, []) %}<p class="p-meta" style="margin:4px 0"><a href="{{ url_for('portal_file_version', token=token, oid=o.id, fid=f.id, vid=v.id) }}">Версия {{ v.version }} · {{ v.name }}</a> · {{ v.uploaded }}</p>{% endfor %}
  </details>{% endif %}
  <details style="margin:6px 0 0"><summary class="p-meta" style="cursor:pointer">Отправить коллеге на согласование</summary>
    <form method="post" action="{{ url_for('portal_file_share', token=token, oid=o.id, fid=f.id) }}" style="margin-top:6px"><button class="p-btn small ghost" type="submit">Создать временную ссылку на 7 дней</button></form>
    <p class="p-meta" style="margin:4px 0 0">Коллега увидит только этот готовый файл. Ссылку можно закрыть в любой момент.</p>
  </details>
  {% if is_img %}
  <div class="p-preview">
    <img src="{{ url_for('portal_file_raw', token=token, oid=o.id, fid=f.id) }}" alt="{{ f.name }}" loading="lazy">
    {% for a in amap.get(f.id, []) %}<span class="p-dot" style="left:{{ a.x }}%;top:{{ a.y }}%" title="{{ a.text }} — {{ a.author_name }}">{{ loop.index }}</span>{% endfor %}
  </div>
  <form class="p-noteform" method="post" action="{{ url_for('portal_annotate', token=token, oid=o.id, fid=f.id) }}">
    <input type="hidden" name="x" value="50"><input type="hidden" name="y" value="50">
    <div class="p-form-row"><input name="text" placeholder="Замечание: нажмите на макет и опишите, что поправить" required><button class="p-btn small" type="submit">Добавить</button></div>
  </form>
  <p class="p-meta" style="margin:4px 0 0">Нажмите на изображение, чтобы указать место замечания.</p>
  {% endif %}
  {% for a in amap.get(f.id, []) %}<div class="p-note"><b>{{ a.author_name or 'Клиент' }}</b> <span class="p-meta">{{ a.created }}</span><br>{{ a.text }}</div>{% endfor %}
</div>{% endfor %}
</div>
{% if shares %}<div class="p-card"><h2 style="font-size:15px;margin:0 0 6px">Временные ссылки на работы</h2>
{% for s in shares %}<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;justify-content:space-between;margin:6px 0"><a href="{{ public_base_url }}/r/{{ s.token }}" target="_blank" rel="noopener" style="word-break:break-all;font-size:12px">{{ public_base_url }}/r/{{ s.token }}</a><form method="post" action="{{ url_for('portal_share_revoke', token=token, oid=o.id, sid=s.id) }}"><button class="p-btn small ghost">Закрыть</button></form></div>{% endfor %}</div>{% endif %}
{% else %}<div class="p-card"><p class="p-empty">Готовых работ пока нет.</p></div>{% endif %}
{% if documents %}<h2 style="font-size:17px;margin:18px 6px 0" id="docs">Документы</h2>
<div class="p-card">{% for d in documents %}<p style="margin:6px 0"><a class="p-fname" href="{{ url_for('portal_document', token=token, oid=o.id, fid=d.id) }}">📄 {{ d.name }}</a> <span class="p-meta">({{ (d.size or 0)//1024 }} КБ · {{ d.uploaded }})</span></p>{% endfor %}</div>{% endif %}
<h2 style="font-size:17px;margin:18px 6px 0" id="chat">Обсуждение</h2>
<div class="p-card">
  <div class="p-chat">
  {% for m in msgs %}<div class="p-msg {{ m.author_type }}"><div class="p-meta"><b>{{ m.author_name or ('Студия' if m.author_type != 'client' else c.name) }}</b> · {{ m.created }}</div>{{ m.text }}</div>{% endfor %}
  {% if not msgs %}<p class="p-empty" style="margin:0">Сообщений пока нет. Напишите нам.</p>{% endif %}
  </div>
  <form method="post" action="{{ url_for('portal_message', token=token, oid=o.id) }}" style="margin-top:10px">
    <textarea name="text" rows="2" placeholder="Ваше сообщение..." required maxlength="2000"></textarea>
    <div class="p-row"><button class="p-btn" type="submit">Отправить</button></div>
  </form>
</div>
{% if o.status == 'Выполнен' %}
<div class="p-card" id="feedback"><h2 style="font-size:17px;margin:0 0 6px">Оценка работы</h2>
{% if feedback %}<p class="p-meta" style="margin:0 0 6px">Ваша оценка: <b>{{ '★' * feedback.rating }}{{ '☆' * (5 - feedback.rating) }}</b> · {{ feedback.created[:16] }}{% if feedback.author %} · {{ feedback.author }}{% endif %}</p>{% if feedback.text %}<p style="white-space:pre-wrap;margin:4px 0 8px">{{ feedback.text }}</p>{% endif %}{% endif %}
<form method="post" action="{{ url_for('portal_feedback', token=token, oid=o.id) }}">
  <div class="p-stars">{% for i in range(1, 6) %}<label><input type="radio" name="rating" value="{{ i }}" {{ 'checked' if (feedback and feedback.rating == i) or (not feedback and i == 5) }} style="width:auto"> {{ i }} ★</label>{% endfor %}</div>
  <textarea name="text" rows="3" maxlength="2000" placeholder="Что понравилось, что можно улучшить" style="margin-top:8px">{{ feedback.text if feedback else '' }}</textarea>
  <div class="p-row"><button class="p-btn" type="submit">{{ 'Обновить отзыв' if feedback else 'Отправить отзыв' }}</button></div>
</form></div>
{% endif %}
<p class="p-foot">{{ studio }} · <a href="{{ url_for('client_portal', token=token) }}">← В личный кабинет</a></p>
</div>
<script>
document.querySelectorAll('.p-preview').forEach(function(box){
  box.addEventListener('click',function(e){
    var r=box.getBoundingClientRect();
    var x=Math.max(0,Math.min(100,(e.clientX-r.left)/r.width*100));
    var y=Math.max(0,Math.min(100,(e.clientY-r.top)/r.height*100));
    var form=box.parentElement.querySelector('.p-noteform');
    if(!form)return;
    form.querySelector('input[name=x]').value=x.toFixed(1);
    form.querySelector('input[name=y]').value=y.toFixed(1);
    var old=box.querySelector('.p-dot.tmp');if(old)old.remove();
    var d=document.createElement('span');d.className='p-dot tmp';d.style.left=x+'%';d.style.top=y+'%';d.textContent='+';box.appendChild(d);
    form.querySelector('input[name=text]').focus();
  });
});
</script>
<script>
(function(){
  var chat = document.querySelector('.p-chat');
  if(chat) chat.scrollTop = chat.scrollHeight;
  try { var y = sessionStorage.getItem('p-scroll'); if(y !== null){ sessionStorage.removeItem('p-scroll'); window.scrollTo(0, +y); } } catch(e){}
  var dirty = false, last = Date.now();
  document.addEventListener('input', function(){ dirty = true; last = Date.now(); });
  document.addEventListener('focusin', function(){ last = Date.now(); });
  setInterval(function(){
    if(document.visibilityState !== 'visible') return;
    if(dirty || Date.now() - last < 90000) return;
    if(document.querySelector('textarea:focus,input:focus')) return;
    try { sessionStorage.setItem('p-scroll', String(window.scrollY)); } catch(e){}
    location.reload();
  }, 30000);
})();
if('serviceWorker' in navigator){ navigator.serviceWorker.register({{ sw_url|tojson }}, {scope: {{ sw_scope|tojson }}}).catch(function(){}); }
</script>
</body></html>"""

def portal_client_or_404(token):
    """Клиент по ссылке кабинета."""
    c = db().execute("SELECT * FROM clients WHERE portal_token=? AND portal_token IS NOT NULL AND portal_token<>''",
                     (token,)).fetchone()
    if not c: abort(404)
    return c

def portal_expired():
    info = company_info()
    contacts = " · ".join(x for x in (info.get("phone") or "", info.get("email") or "") if x)
    contact_html = f"<p>Свяжитесь со студией: {_html.escape(contacts)}</p>" if contacts else ""
    return simple_page("Ссылка устарела",
                       "<p>Срок ссылки на личный кабинет истёк. Попросите студию прислать новую.</p>"
                       f"{contact_html}")

def portal_log(c, action, oid=None):
    try:
        db().execute("INSERT INTO share_access(order_id,token,at,ip,action) VALUES(?,?,?,?,?)",
                     (oid, c["portal_token"], iso_now(), request.remote_addr, action)); db().commit()
    except sqlite3.Error:
        pass

def portal_contacts():
    info = company_info()
    return " · ".join(x for x in (info.get("phone") or "", info.get("email") or "") if x)

def portal_client_stats(cid):
    """Аналитика кабинета для студии: входы, последнее действие, работы ждут одобрения."""
    c = db().execute("SELECT * FROM clients WHERE id=?", (cid,)).fetchone()
    tok = c["portal_token"] if c and c["portal_token"] else ""
    res = {"opens": 0, "opens30": 0, "last": "", "pending": 0, "oldest": 0}
    if tok:
        month_ago = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
        res["opens"] = db().execute("SELECT COUNT(*) FROM share_access WHERE token=? AND action='portal_open'",
                                    (tok,)).fetchone()[0]
        res["opens30"] = db().execute("SELECT COUNT(*) FROM share_access WHERE token=? AND action='portal_open' AND at>=?",
                                      (tok, month_ago)).fetchone()[0]
        last = db().execute("SELECT MAX(at) FROM share_access WHERE token=? AND action<>'portal_open'",
                            (tok,)).fetchone()[0]
        res["last"] = (last or "")[:16]
    pend = db().execute(
        "SELECT f.uploaded FROM files f JOIN orders o ON o.id=f.order_id "
        "WHERE o.client_id=? AND o.archived=0 AND f.kind='result' "
        "AND (f.approval IS NULL OR f.approval='' OR f.approval='pending')", (cid,)).fetchall()
    res["pending"] = len(pend)
    for p in pend:
        try: dt = datetime.strptime(p["uploaded"] or "", "%d.%m.%Y %H:%M")
        except (TypeError, ValueError): continue
        d = (datetime.now() - dt).days
        if d > res["oldest"]: res["oldest"] = d
    return res

def portal_client_order_or_404(c, oid):
    """Заказ из кабинета: только заказ этого клиента и не из архива."""
    o = db().execute("SELECT * FROM orders WHERE id=? AND client_id=? AND archived=0", (oid, c["id"])).fetchone()
    if not o: abort(404)
    return o

def _order_file_path(o, kind, name):
    """Путь к файлу раздела заказа: файл обязан лежать внутри папки заказа."""
    base = order_base(o).resolve()
    p = (base / KINDS[kind] / name).resolve()
    if base not in p.parents: abort(404)
    return p

def portal_file_path(o, fid):
    """Файл заказа для клиента в кабинете: только готовые работы и только существующий."""
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=? AND kind='result'",
                     (fid, o["id"])).fetchone() or abort(404)
    p = _order_file_path(o, "result", r["name"])
    if not p.is_file(): abort(404)
    return r, p

PORTAL_SW_JS = """const CACHE='client-portal-v2';
var OFFLINE = '<!doctype html><html lang="ru"><head><meta charset="utf-8">' +
  '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Нет связи</title>' +
  '<style>body{font-family:system-ui,-apple-system,sans-serif;background:#f1f5f4;color:#0f172a;' +
  'text-align:center;padding:48px 20px;line-height:1.5}a{display:inline-block;margin-top:14px;' +
  'padding:10px 20px;background:#0f766e;color:#fff;border-radius:10px;text-decoration:none;font-weight:600}' +
  '</style></head><body><h2>Нет связи</h2><p>Проверьте интернет и попробуйте снова.</p>' +
  '<a href="">Обновить</a></body></html>';
self.addEventListener('install', function(){ self.skipWaiting(); });
self.addEventListener('activate', function(e){ e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function(e){
  var r = e.request;
  if (r.method !== 'GET') return;
  try { if (new URL(r.url).origin !== self.location.origin) return; } catch (err) { return; }
  e.respondWith(fetch(r).catch(function(){
    if (r.mode === 'navigate') return new Response(OFFLINE, {status: 503, headers: {'Content-Type': 'text/html; charset=utf-8'}});
    return new Response('Нет связи. Проверьте интернет и обновите страницу.',
      {status: 503, headers: {'Content-Type': 'text/plain; charset=utf-8'}});
  }));
});
"""

@app.route("/c/<token>/sw.js")
def client_portal_sw(token):
    """Служебный скрипт кабинета: без него браузер не предлагает установку на телефон."""
    portal_client_or_404(token)
    resp = Response(PORTAL_SW_JS, mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = f"/c/{token}"
    resp.headers["Cache-Control"] = "no-cache"
    return resp

@app.route("/c/<token>/manifest.webmanifest")
def client_portal_manifest(token):
    """Манифест, чтобы кабинет устанавливался на телефон как приложение."""
    portal_client_or_404(token)
    from flask import jsonify
    studio = (company_info().get("name") or "").strip()
    return jsonify({
        "id": url_for("client_portal", token=token),
        "name": f"{studio} — Личный кабинет" if studio else "Личный кабинет",
        "short_name": (studio[:12].strip() or "Кабинет") if studio else "Кабинет",
        "description": "Заказы, оплата, сообщения и готовые работы", "lang": "ru",
        "start_url": url_for("client_portal", token=token),
        "scope": url_for("client_portal", token=token),
        "display": "standalone", "display_override": ["standalone"],
        "background_color": "#f1f5f4", "theme_color": "#0f766e",
        "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}],
    })

@app.route("/c/<token>")
def client_portal(token):
    c = portal_client_or_404(token)
    portal_log(c, "portal_open")
    if not portal_allowed(c):
        return portal_expired()
    rows = db().execute("SELECT * FROM orders WHERE client_id=? AND archived=0 ORDER BY id DESC", (c["id"],)).fetchall()
    total = sum(float(o["amount"] or 0) for o in rows)
    paid = sum(order_paid(o["id"]) for o in rows)
    debt = max(0.0, total - paid)
    cards = []
    for o in rows:
        res_n = db().execute("SELECT COUNT(*) FROM files WHERE order_id=? AND kind='result'", (o["id"],)).fetchone()[0]
        msg_n = db().execute("SELECT COUNT(*) FROM messages WHERE order_id=?", (o["id"],)).fetchone()[0]
        last = db().execute("SELECT text, author_type FROM messages WHERE order_id=? ORDER BY id DESC LIMIT 1", (o["id"],)).fetchone()
        last_txt = ""
        if last:
            last_txt = ("Вы: " if last["author_type"] == "client" else "Студия: ") + (last["text"] or "").replace("\n", " ")[:80]
        pend_n = db().execute("SELECT COUNT(*) FROM files WHERE order_id=? AND kind='result' "
                              "AND (approval IS NULL OR approval='' OR approval='pending')", (o["id"],)).fetchone()[0]
        cards.append({"id": o["id"], "title": o["title"], "status": o["status"] or "", "deadline": o["deadline"],
                      "amount": float(o["amount"] or 0), "paid": order_paid(o["id"]), "debt": order_debt(o),
                      "results": res_n, "pending": pend_n, "msgs": msg_n, "last_msg": last_txt})
    recent = db().execute(
        "SELECT m.*, o.title AS otitle FROM messages m JOIN orders o ON o.id=m.order_id "
        "WHERE o.client_id=? AND o.archived=0 ORDER BY m.id DESC LIMIT 6", (c["id"],)).fetchall()
    studio = company_info().get("name") or "Студия"
    until = portal_until(c)
    until_txt = until.strftime("%d.%m.%Y") if until else "бессрочно"
    sw_url = url_for("client_portal_sw", token=token)
    pending_total = sum(x["pending"] for x in cards)
    last_studio_id = db().execute(
        "SELECT COALESCE(MAX(m.id),0) FROM messages m JOIN orders o ON o.id=m.order_id "
        "WHERE o.client_id=? AND o.archived=0 AND m.author_type<>'client'", (c["id"],)).fetchone()[0]
    nt = []
    if pending_total:
        nt.append(f"Ждут вашего одобрения готовых работ: {pending_total}")
    if debt > 0:
        nt.append(f"Остаток к оплате: {money(debt)}")
    notify_key = f"{pending_total}:{last_studio_id}"
    notify_text = "; ".join(nt) if nt else "Новые события в личном кабинете"
    return render_template_string(PORTAL_HOME_HTML, token=token, c=c, cards=cards, total=total, paid=paid,
                                  debt=debt, recent=recent, studio=studio, contacts=portal_contacts(),
                                  until_txt=until_txt, css=PORTAL_CSS,
                                  actor=portal_actor(c), logged_in=bool(portal_session()),
                                  pending_total=pending_total, notify_key=notify_key, notify_text=notify_text,
                                  sw_url=sw_url, sw_scope=url_for("client_portal", token=token))

@app.route("/c/<token>/order/<int:oid>")
def portal_order(token, oid):
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    portal_log(c, "portal_open", oid)
    amount = float(o["amount"] or 0)
    paid = order_paid(oid)
    debt = order_debt(o)
    results = db().execute("SELECT * FROM files WHERE order_id=? AND kind='result' ORDER BY id DESC", (oid,)).fetchall()
    msgs = db().execute("SELECT * FROM messages WHERE order_id=? ORDER BY id ASC", (oid,)).fetchall()
    anns = db().execute("SELECT * FROM annotations WHERE order_id=? ORDER BY id", (oid,)).fetchall()
    amap = {}
    for a in anns: amap.setdefault(a["file_id"], []).append(a)
    payments = db().execute("SELECT * FROM payments WHERE order_id=? ORDER BY id DESC", (oid,)).fetchall()
    items, base, qtotal, qdisc = quote_totals(o)
    quote_items = [{"name": i["name"],
                    "qty_text": (f"{float(i['qty'] or 0):g}" if float(i["qty"] or 0) != 1 else ""),
                    "sum": float(i["qty"] or 0) * float(i["price"] or 0)} for i in items]
    studio = company_info().get("name") or "Студия"
    pending_n = sum(1 for f in results if (f["approval"] or "pending") == "pending")
    approved_n = sum(1 for f in results if f["approval"] == "approved")
    # версии готовых работ (для клиента — только по готовым работам)
    versions = {}
    for f in results:
        vs = db().execute("SELECT * FROM file_versions WHERE file_id=? ORDER BY version DESC", (f["id"],)).fetchall()
        if vs: versions[f["id"]] = vs
    documents = db().execute("SELECT * FROM files WHERE order_id=? AND kind='document' ORDER BY id DESC", (oid,)).fetchall()
    shares = db().execute("SELECT * FROM file_shares WHERE order_id=? AND revoked=0 "
                          "AND (expires_at IS NULL OR expires_at='' OR expires_at>=?) ORDER BY id DESC",
                          (oid, iso_now())).fetchall()
    feedback = db().execute("SELECT * FROM order_feedback WHERE order_id=? ORDER BY id DESC LIMIT 1", (oid,)).fetchone()
    # этапы заказа
    steps = [{"title": "Заказ создан", "done": True, "at": (o["created"] or "")[:16]}]
    quote_approved = (o["quote_client_status"] == "approved")
    quote_changed = bool(quote_approved and o["quote_client_total"] is not None
                         and abs(float(o["quote_client_total"] or 0) - float(qtotal or 0)) > 0.009)
    if quote_items:
        steps.append({"title": "Состав работ согласован",
                      "done": quote_approved and not quote_changed,
                      "at": (o["quote_client_at"] or "")[:16] if quote_approved else ""})
    steps.append({"title": "Работа в процессе",
                  "done": o["status"] in ("В работе", "На проверке", "Выполнен") or bool(results), "at": ""})
    steps.append({"title": "Готовые работы переданы", "done": bool(results),
                  "at": ((results[-1]["uploaded"] or "") if results else "")})
    steps.append({"title": "Работы приняты клиентом",
                  "done": bool(results) and pending_n == 0 and approved_n > 0, "at": ""})
    steps.append({"title": "Заказ выполнен", "done": o["status"] == "Выполнен",
                  "at": (o["completed_at"] or "")[:16]})
    if amount > 0:
        last_pay = db().execute("SELECT created FROM payments WHERE order_id=? ORDER BY id DESC LIMIT 1", (oid,)).fetchone()
        steps.append({"title": "Оплачено", "done": debt <= 0,
                      "at": ((last_pay["created"] or "")[:16] if last_pay and debt <= 0 else "")})
    done_n = sum(1 for s in steps if s["done"])
    progress_pct = int(round(100.0 * done_n / len(steps))) if steps else 0
    next_step = next((s["title"] for s in steps if not s["done"]), "Всё готово")
    return render_template_string(PORTAL_ORDER_HTML, token=token, c=c, o=o, amount=amount, paid=paid, debt=debt,
                                  results=results, msgs=msgs, amap=amap, payments=payments,
                                  pending_n=pending_n, approved_n=approved_n,
                                  versions=versions, documents=documents, shares=shares,
                                  feedback=feedback, steps=steps, progress_pct=progress_pct, next_step=next_step,
                                  quote_approved=quote_approved, quote_changed=quote_changed,
                                  quote_client_note=o["quote_client_note"] or "",
                                  quote_items=quote_items, quote_total=qtotal, quote_disc=qdisc,
                                  studio=studio, css=PORTAL_CSS, actor=portal_actor(c),
                                  public_base_url=public_base(), logged_in=bool(portal_session()),
                                  sw_url=url_for("client_portal_sw", token=token),
                                  sw_scope=url_for("client_portal", token=token))

@app.route("/c/<token>/order/<int:oid>/pay")
def portal_pay(token, oid):
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    if order_debt(o) <= 0:
        flash("Заказ уже оплачен. Спасибо!")
        return redirect(url_for("portal_order", token=token, oid=oid))
    pt = ensure_pay_token(o)
    portal_log(c, "portal_pay", oid)
    debt = order_debt(o)
    raw = (request.args.get("amount") or "").strip().replace(",", ".")
    if raw:
        try:
            amt = round(float(raw), 2)
            if 0 < amt < debt:
                return redirect(url_for("pay_page", token=pt, cabinet=1, amount=f"{amt:.2f}"))
        except ValueError:
            pass
    return redirect(url_for("pay_page", token=pt, cabinet=1))

@app.route("/c/<token>/order/<int:oid>/message", methods=["POST"])
def portal_message(token, oid):
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    if not rate_limit("portal_msg", 30, 600):
        flash("Слишком много сообщений. Попробуйте через несколько минут.")
        return redirect(url_for("portal_order", token=token, oid=oid) + "#chat")
    text = (request.form.get("text") or "").strip()[:2000]
    if text:
        db().execute("INSERT INTO messages(order_id,author_type,author_name,text,created) VALUES(?,?,?,?,?)",
                     (oid, "client", portal_actor(c), text, datetime.now().strftime("%d.%m.%Y %H:%M")))
        db().commit(); touch(oid); mark_client_replied(oid)
        push(f"💬 Клиент {portal_actor(c)} по заказу №{oid}: {text[:300]}".strip())
    return redirect(url_for("portal_order", token=token, oid=oid) + "#chat")

@app.route("/c/<token>/order/<int:oid>/file/<int:fid>/approve", methods=["POST"])
def portal_file_approve(token, oid, fid):
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=? AND kind='result'",
                     (fid, oid)).fetchone() or abort(404)
    db().execute("UPDATE files SET approval='approved' WHERE id=?", (fid,)); db().commit(); touch(oid)
    portal_log(c, "approve", oid)
    push(f"✅ Клиент одобрил файл «{r['name']}» (заказ №{oid})")
    flash("Файл одобрен. Спасибо!")
    return redirect(url_for("portal_order", token=token, oid=oid) + f"#file-{fid}")

@app.route("/c/<token>/order/<int:oid>/file/<int:fid>/reject", methods=["POST"])
def portal_file_reject(token, oid, fid):
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=? AND kind='result'",
                     (fid, oid)).fetchone() or abort(404)
    db().execute("UPDATE files SET approval='rejected' WHERE id=?", (fid,)); db().commit(); touch(oid)
    portal_log(c, "reject", oid)
    push(f"❌ Клиент отклонил файл «{r['name']}» (заказ №{oid})")
    flash("Файл отклонён. Напишите в замечании или в чате, что поправить.")
    return redirect(url_for("portal_order", token=token, oid=oid) + f"#file-{fid}")

@app.route("/c/<token>/order/<int:oid>/annotate/<int:fid>", methods=["POST"])
def portal_annotate(token, oid, fid):
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    f = db().execute("SELECT * FROM files WHERE id=? AND order_id=? AND kind='result'",
                     (fid, oid)).fetchone() or abort(404)
    if not rate_limit("portal_note", 30, 600):
        flash("Слишком много замечаний. Попробуйте через несколько минут.")
        return redirect(url_for("portal_order", token=token, oid=oid) + "#files")
    text = (request.form.get("text") or "").strip()[:1000]
    if not text:
        flash("Напишите замечание")
        return redirect(url_for("portal_order", token=token, oid=oid) + "#files")
    try:
        x = max(0.0, min(100.0, float(request.form.get("x") or 50)))
        y = max(0.0, min(100.0, float(request.form.get("y") or 50)))
    except ValueError:
        x = y = 50.0
    db().execute("INSERT INTO annotations(file_id,order_id,x,y,text,author_type,author_name,created) VALUES(?,?,?,?,?,?,?,?)",
                 (fid, oid, x, y, text, "client", portal_actor(c), iso_now())); db().commit()
    touch(oid)
    portal_log(c, "annotate", oid)
    push(f"💬 Заказ №{oid}: замечание клиента на макете «{f['name']}» — {text}")
    flash("Замечание добавлено")
    return redirect(url_for("portal_order", token=token, oid=oid) + "#files")

@app.route("/c/<token>/order/<int:oid>/f/<int:fid>")
def portal_file(token, oid, fid):
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    r, p = portal_file_path(o, fid)
    log_share(o, "download", c["portal_token"])
    return send_file(p, as_attachment=True, download_name=r["name"])

@app.route("/c/<token>/order/<int:oid>/f/<int:fid>/raw")
def portal_file_raw(token, oid, fid):
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    r, p = portal_file_path(o, fid)
    if p.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"): abort(404)
    resp = send_file(p)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp

@app.route("/c/<token>/order/<int:oid>/approve-all", methods=["POST"])
def portal_approve_all(token, oid):
    """Приёмка всех готовых работ одним нажатием."""
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    ids = [r["id"] for r in db().execute(
        "SELECT id FROM files WHERE order_id=? AND kind='result' AND (approval IS NULL OR approval='' OR approval='pending')",
        (oid,)).fetchall()]
    if ids:
        db().execute("UPDATE files SET approval='approved' WHERE order_id=? AND kind='result' "
                     "AND (approval IS NULL OR approval='' OR approval='pending')", (oid,)); db().commit()
        touch(oid)
        portal_log(c, "approve_all", oid)
        push(f"✅ Клиент одобрил все готовые работы ({len(ids)}) по заказу №{oid} «{o['title']}»")
        flash(f"Одобрено работ: {len(ids)}. Спасибо!")
    else:
        flash("Нет работ, ждущих одобрения")
    return redirect(url_for("portal_order", token=token, oid=oid) + "#files")

@app.route("/c/<token>/order/<int:oid>/quote/approve", methods=["POST"])
def portal_quote_approve(token, oid):
    """Согласование состава работ и суммы (КП) прямо в кабинете."""
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    items, _base, total, _disc = quote_totals(o)
    if not items:
        flash("В заказе пока нет состава работ")
        return redirect(url_for("portal_order", token=token, oid=oid))
    db().execute("UPDATE orders SET quote_client_status='approved', quote_client_total=?, quote_client_at=?, "
                 "quote_client_note='' WHERE id=?", (float(total or 0), iso_now(), oid)); db().commit()
    touch(oid)
    portal_log(c, "quote_approve", oid)
    push(f"✅ Клиент согласовал состав работ и сумму {money(total)} по заказу №{oid} «{o['title']}»")
    flash("Состав работ и сумма согласованы. Спасибо!")
    return redirect(url_for("portal_order", token=token, oid=oid) + "#quote")

@app.route("/c/<token>/order/<int:oid>/quote/revise", methods=["POST"])
def portal_quote_revise(token, oid):
    """Клиент просит изменить состав работ или сумму."""
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    note = (request.form.get("note") or "").strip()[:1000]
    if not note:
        flash("Напишите, что изменить в составе работ")
        return redirect(url_for("portal_order", token=token, oid=oid) + "#quote")
    if not rate_limit("portal_note", 30, 600):
        flash("Слишком много сообщений. Попробуйте через несколько минут.")
        return redirect(url_for("portal_order", token=token, oid=oid) + "#quote")
    db().execute("UPDATE orders SET quote_client_status='revision', quote_client_total=NULL, "
                 "quote_client_at=?, quote_client_note=? WHERE id=?", (iso_now(), note, oid)); db().commit()
    touch(oid)
    portal_log(c, "quote_revise", oid)
    push(f"✏️ Клиент просит изменить состав работ по заказу №{oid} «{o['title']}»: {note[:300]}")
    flash("Замечания по составу работ отправлены студии")
    return redirect(url_for("portal_order", token=token, oid=oid) + "#quote")

@app.route("/c/<token>/order/<int:oid>/installment", methods=["POST"])
def portal_installment(token, oid):
    """Запрос клиента на оплату частями (рассрочку)."""
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    if order_debt(o) <= 0:
        flash("Заказ уже оплачен. Спасибо!")
        return redirect(url_for("portal_order", token=token, oid=oid))
    if not rate_limit("portal_inst", 10, 600):
        flash("Слишком много запросов. Попробуйте через несколько минут.")
        return redirect(url_for("portal_order", token=token, oid=oid))
    text = (request.form.get("text") or "").strip()[:1000]
    who = portal_actor(c)
    msg = f"Прошу оплату частями. Остаток по заказу: {money(order_debt(o))}" + (f". {text}" if text else "")
    db().execute("INSERT INTO messages(order_id,author_type,author_name,text,created) VALUES(?,?,?,?,?)",
                 (oid, "client", who, msg, datetime.now().strftime("%d.%m.%Y %H:%M")))
    db().commit(); touch(oid); mark_client_replied(oid)
    portal_log(c, "installment", oid)
    push(f"💳 Клиент {who} просит оплату частями по заказу №{oid} «{o['title']}»")
    flash("Запрос на оплату частями отправлен студии. Мы свяжемся с вами.")
    return redirect(url_for("portal_order", token=token, oid=oid) + "#chat")

@app.route("/c/<token>/order/<int:oid>/feedback", methods=["POST"])
def portal_feedback(token, oid):
    """Оценка и отзыв клиента после сдачи заказа."""
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    if o["status"] != "Выполнен":
        flash("Отзыв можно оставить после выполнения заказа")
        return redirect(url_for("portal_order", token=token, oid=oid))
    try: rating = int(request.form.get("rating") or 0)
    except (TypeError, ValueError): rating = 0
    rating = max(1, min(5, rating))
    text = (request.form.get("text") or "").strip()[:2000]
    who = portal_actor(c)
    old = db().execute("SELECT id FROM order_feedback WHERE order_id=? ORDER BY id DESC LIMIT 1", (oid,)).fetchone()
    if old:
        db().execute("UPDATE order_feedback SET rating=?, text=?, author=?, created=? WHERE id=?",
                     (rating, text, who, iso_now(), old["id"]))
    else:
        db().execute("INSERT INTO order_feedback(order_id,client_id,rating,text,author,created) VALUES(?,?,?,?,?,?)",
                     (oid, c["id"], rating, text, who, iso_now()))
    db().commit(); touch(oid)
    portal_log(c, "feedback", oid)
    push(f"⭐ Отзыв клиента {who} по заказу №{oid}: оценка {rating}/5" + (f" — {text[:200]}" if text else ""))
    flash("Спасибо за отзыв!")
    return redirect(url_for("portal_order", token=token, oid=oid) + "#feedback")

@app.route("/c/<token>/order/<int:oid>/file/<int:fid>/share", methods=["POST"])
def portal_file_share(token, oid, fid):
    """Временная публичная ссылка на готовую работу для согласования с коллегами."""
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    _r, p = portal_file_path(o, fid)
    tok = secrets.token_urlsafe(12)
    exp = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    db().execute("INSERT INTO file_shares(token,file_id,order_id,client_id,created,expires_at,revoked) "
                 "VALUES(?,?,?,?,?,?,0)", (tok, fid, oid, c["id"], iso_now(), exp)); db().commit()
    portal_log(c, "share_file", oid)
    link = public_base() + url_for("public_file_share", tok=tok)
    flash(f"Ссылка на согласование создана (действует 7 дней): {link}")
    return redirect(url_for("portal_order", token=token, oid=oid) + f"#file-{fid}")

@app.route("/c/<token>/order/<int:oid>/share/<int:sid>/revoke", methods=["POST"])
def portal_share_revoke(token, oid, sid):
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    db().execute("UPDATE file_shares SET revoked=1 WHERE id=? AND order_id=?", (sid, oid)); db().commit()
    portal_log(c, "share_revoke", oid)
    flash("Ссылка на согласование закрыта")
    return redirect(url_for("portal_order", token=token, oid=oid) + "#files")

@app.route("/c/<token>/order/<int:oid>/files.zip")
def portal_files_zip(token, oid):
    """Все готовые работы заказа одним архивом."""
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    rows = db().execute("SELECT * FROM files WHERE order_id=? AND kind='result' ORDER BY name", (oid,)).fetchall()
    buf = io.BytesIO(); used = set()
    base = order_base(o).resolve()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for row in rows:
            p = (base / KINDS["result"] / row["name"]).resolve()
            if base not in p.parents or not p.is_file(): continue
            name = row["name"]; i = 1
            while name in used:
                name = f"{Path(row['name']).stem} ({i}){Path(row['name']).suffix}"; i += 1
            used.add(name); zf.write(p, name)
    if not used:
        flash("Готовых работ пока нет")
        return redirect(url_for("portal_order", token=token, oid=oid) + "#files")
    buf.seek(0)
    portal_log(c, "zip_download", oid)
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name=f"Заказ_{oid}_готовые_работы.zip")

@app.route("/c/<token>/order/<int:oid>/f/<int:fid>/v/<int:vid>")
def portal_file_version(token, oid, fid, vid):
    """Старая версия готовой работы из истории версий."""
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=? AND kind='result'", (fid, oid)).fetchone() or abort(404)
    v = db().execute("SELECT * FROM file_versions WHERE id=? AND file_id=?", (vid, fid)).fetchone() or abort(404)
    p = Path(v["path"]).resolve()
    if order_base(o).resolve() not in p.parents or not p.is_file(): abort(404)
    portal_log(c, "download", oid)
    return send_file(p, as_attachment=True, download_name=v["name"])

@app.route("/c/<token>/order/<int:oid>/doc/<int:fid>")
def portal_document(token, oid, fid):
    """Документ для клиента (чек, акт, договор), загруженный студией."""
    c = portal_client_or_404(token)
    if not portal_allowed(c):
        return portal_expired()
    o = portal_client_order_or_404(c, oid)
    r = db().execute("SELECT * FROM files WHERE id=? AND order_id=? AND kind='document'", (fid, oid)).fetchone() or abort(404)
    p = _order_file_path(o, "document", r["name"])
    if not p.is_file(): abort(404)
    portal_log(c, "doc_download", oid)
    return send_file(p, as_attachment=True, download_name=r["name"])

def _public_share_or_404(tok):
    """Публичная ссылка на готовую работу: только действующая и только для готовой работы."""
    s = db().execute("SELECT * FROM file_shares WHERE token=? AND revoked=0", (tok,)).fetchone() or abort(404)
    if s["expires_at"] and s["expires_at"] < iso_now(): abort(404)
    o = db().execute("SELECT * FROM orders WHERE id=?", (s["order_id"],)).fetchone()
    f = db().execute("SELECT * FROM files WHERE id=? AND order_id=? AND kind='result'",
                     (s["file_id"], s["order_id"])).fetchone()
    if not o or not f: abort(404)
    return s, o, f

def _public_share_file(tok):
    s, o, f = _public_share_or_404(tok)
    p = _order_file_path(o, "result", f["name"])
    if not p.is_file(): abort(404)
    return s, o, f, p

@app.route("/r/<tok>")
def public_file_share(tok):
    s, o, f = _public_share_or_404(tok)
    studio = company_info().get("name") or "Студия"
    is_img = f["name"].lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"))
    preview = (f"<p style='text-align:center'><img src='{url_for('public_file_share_raw', tok=tok)}' "
               f"alt='{_html.escape(f['name'])}' style='max-width:100%;max-height:70vh;border-radius:10px;border:1px solid #e2e8f0'></p>") if is_img else ""
    body = (f"<p><b>{_html.escape(studio)}</b></p>"
            f"<p>Готовая работа: <b>{_html.escape(f['name'])}</b> ({(f['size'] or 0)//1024} КБ)</p>{preview}"
            f"<p><a class='btn' href='{url_for('public_file_share_download', tok=tok)}'>Скачать файл</a></p>"
            f"<p class='mute' style='text-align:center'>Ссылка временная. Не передавайте её третьим лицам.</p>")
    css = "body{max-width:720px}.btn{display:inline-block;padding:11px 20px;background:#0f766e;color:#fff;border-radius:10px;text-decoration:none;font-weight:600}"
    resp = make_response(simple_page(f"Файл «{f['name']}» — {studio}", body, css))
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp

@app.route("/r/<tok>/f")
def public_file_share_download(tok):
    s, o, f, p = _public_share_file(tok)
    resp = send_file(p, as_attachment=True, download_name=f["name"])
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp

@app.route("/r/<tok>/raw")
def public_file_share_raw(tok):
    s, o, f, p = _public_share_file(tok)
    if p.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"): abort(404)
    resp = send_file(p)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp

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

# ---------- 3.25: чек-лист, теги, версии КП, сводка, массовая печать, шаблоны документов ----------
def _clean_date(v):
    v = (v or "").strip()[:10]
    if not v: return ""
    try: return date.fromisoformat(v).isoformat()
    except ValueError: return ""

def checklist_rows(oid):
    return db().execute("SELECT * FROM order_checklist WHERE order_id=? ORDER BY sort, id", (oid,)).fetchall()

def checklist_add_defaults(oid):
    """Добавляет стандартные пункты чек-листа, если их ещё нет. Возвращает число добавленных."""
    have = {r["title"] for r in checklist_rows(oid)}
    n = 0
    for i, title in enumerate(orders_features.CHECKLIST_DEFAULT):
        if title in have: continue
        db().execute("INSERT INTO order_checklist(order_id,title,sort,created) VALUES(?,?,?,?)",
                     (oid, title, i, iso_now()))
        n += 1
    if n: db().commit()
    return n

def checklist_progress(rows):
    return sum(1 for r in rows if r["done"]), len(rows)

def parse_tags(raw):
    return orders_features.parse_tags(raw)

def followup_clients():
    """Клиенты, с которыми пора связаться: дата следующего контакта наступила."""
    return db().execute("SELECT * FROM clients WHERE next_contact IS NOT NULL AND next_contact<>'' "
                        "AND next_contact<=? ORDER BY next_contact", (date.today().isoformat(),)).fetchall()

def quote_snapshot(oid, note=""):
    """Сохраняет снимок текущих позиций и суммы КП."""
    o = get_order(oid)
    items, base, total, disc = quote_totals(o)
    data = [{"name": i["name"], "qty": float(i["qty"] or 0), "price": float(i["price"] or 0)} for i in items]
    cur = db().execute(
        "INSERT INTO quote_revisions(order_id,at,who,kind,discount,items_json,base,total,note) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (oid, iso_now(), actor(), o["quote_kind"] or "КП", disc,
         json.dumps(data, ensure_ascii=False), base, total, note))
    db().commit()
    return cur.lastrowid

def digest_text():
    """Текст ежедневной сводки: сроки, задачи, долг, контакты с клиентами."""
    today = date.today()
    lines = [f"📋 Сводка панели заказов на {today.strftime('%d.%m.%Y')}"]
    late, soon = [], []
    for o in db().execute("SELECT * FROM orders WHERE archived=0 AND status<>'Выполнен'").fetchall():
        if not o["deadline"]: continue
        try: d = (date.fromisoformat(o["deadline"]) - today).days
        except ValueError: continue
        if d < 0: late.append((o, d))
        elif d <= SOON_DAYS: soon.append((o, d))
    if late:
        lines.append(f"⏰ Просрочено заказов: {len(late)}")
        for o, _d in sorted(late, key=lambda x: x[1])[:10]:
            lines.append(f"• №{o['id']} «{o['title']}» — срок {fmt_date(o['deadline'])}")
    else:
        lines.append("✅ Просроченных заказов нет")
    if soon:
        lines.append(f"📅 Срок скоро: {len(soon)}")
        for o, d in sorted(soon, key=lambda x: x[1])[:10]:
            lines.append(f"• №{o['id']} «{o['title']}» — через {d} дн.")
    tlate = db().execute(
        "SELECT t.title, t.due, t.order_id FROM tasks t JOIN orders o ON o.id=t.order_id "
        "WHERE t.status NOT IN ('Выполнена','Отменена') AND o.archived=0 "
        "AND t.due IS NOT NULL AND t.due<>'' AND t.due<?", (today.isoformat(),)).fetchall()
    if tlate:
        lines.append(f"☑ Просрочено задач: {len(tlate)}")
        for t in tlate[:10]:
            lines.append(f"• «{t['title']}» (заказ №{t['order_id']}) — {fmt_date(t['due'])}")
    debt_rows = db().execute(
        "SELECT o.amount, COALESCE(SUM(p.amount),0) paid FROM orders o "
        "LEFT JOIN payments p ON p.order_id=o.id WHERE o.archived=0 GROUP BY o.id").fetchall()
    debt = sum(max(0.0, float(r["amount"] or 0) - float(r["paid"] or 0)) for r in debt_rows)
    if debt > 0: lines.append(f"💰 Общий долг: {money(debt)}")
    fu = followup_clients()
    if fu:
        lines.append(f"📞 Пора связаться с клиентами: {len(fu)}")
        for c in fu[:10]:
            lines.append(f"• {c['name']} — {fmt_date(c['next_contact'])}")
    return "\n".join(lines)

def send_digest():
    return notify_external(digest_text())

def _can_touch_order(o):
    u = getattr(g, "user", None)
    if not u: return False
    if u["role"] in ("manager", "owner"): return True
    return u["role"] == "executor" and o["assignee_id"] == u["id"]

@app.route("/order/<int:oid>/checklist/init", methods=["POST"])
@manager_only
def checklist_init(oid):
    get_order(oid)
    n = checklist_add_defaults(oid)
    flash("Чек-лист готовности добавлен" if n else "Стандартные пункты уже есть")
    return redirect(url_for("order", oid=oid) + "#sec-checklist")

@app.route("/order/<int:oid>/checklist/add", methods=["POST"])
@manager_only
def checklist_add(oid):
    get_order(oid)
    title = (request.form.get("title") or "").strip()[:200]
    if not title:
        flash("Укажите пункт чек-листа"); return redirect(url_for("order", oid=oid) + "#sec-checklist")
    nsort = db().execute("SELECT COALESCE(MAX(sort),0)+1 FROM order_checklist WHERE order_id=?", (oid,)).fetchone()[0]
    db().execute("INSERT INTO order_checklist(order_id,title,sort,created) VALUES(?,?,?,?)",
                 (oid, title, nsort, iso_now())); db().commit()
    return redirect(url_for("order", oid=oid) + "#sec-checklist")

@app.route("/check/<int:iid>/toggle", methods=["POST"])
def checklist_toggle(iid):
    r = db().execute("SELECT * FROM order_checklist WHERE id=?", (iid,)).fetchone() or abort(404)
    o = get_order(r["order_id"])
    if not _can_touch_order(o): abort(403)
    done = 0 if r["done"] else 1
    db().execute("UPDATE order_checklist SET done=?, done_at=? WHERE id=?",
                 (done, iso_now() if done else None, iid)); db().commit()
    if done: audit("checklist", "order", o["id"], note=f"Готово: {r['title']}")
    return redirect(url_for("order", oid=o["id"]) + "#sec-checklist")

@app.route("/check/<int:iid>/delete", methods=["POST"])
@manager_only
def checklist_delete(iid):
    r = db().execute("SELECT * FROM order_checklist WHERE id=?", (iid,)).fetchone() or abort(404)
    db().execute("DELETE FROM order_checklist WHERE id=?", (iid,)); db().commit()
    return redirect(url_for("order", oid=r["order_id"]) + "#sec-checklist")

@app.route("/order/<int:oid>/quote/revision", methods=["POST"])
@manager_only
def quote_revision_save(oid):
    get_order(oid)
    note = (request.form.get("note") or "").strip()[:200]
    quote_snapshot(oid, note or "Сохранено вручную")
    flash("Версия КП сохранена")
    return redirect(url_for("quote_page", oid=oid) + "#revisions")

@app.route("/order/<int:oid>/quote/revision/<int:rid>")
@manager_only
def quote_revision_view(oid, rid):
    o = get_order(oid)
    rev = db().execute("SELECT * FROM quote_revisions WHERE id=? AND order_id=?", (rid, oid)).fetchone() or abort(404)
    try: old_items = json.loads(rev["items_json"] or "[]")
    except ValueError: old_items = []
    items, base, total, disc = quote_totals(o)
    cur_items = [{"name": i["name"], "qty": float(i["qty"] or 0), "price": float(i["price"] or 0)} for i in items]
    cmp_rows = orders_features.quote_compare(old_items, cur_items)
    e = _html.escape
    old_base, old_total = float(rev["base"] or 0), float(rev["total"] or 0)
    body = (f"<div class='tabs'><a class='tab' href='{url_for('quote_page', oid=oid)}'>← К текущему КП</a></div>"
            f"<div class='box'><h2>Версия №{rev['id']} от {e((rev['at'] or '')[:16])}</h2>"
            f"<p class='mute'>{e(rev['note'] or '')} · {e(rev['kind'] or 'КП')} · скидка {float(rev['discount'] or 0):g}%</p>"
            f"<div class='kpi'><div><span>Сумма тогда</span><b>{money(old_base)}</b></div>"
            f"<div><span>Итого тогда</span><b>{money(old_total)}</b></div>"
            f"<div><span>Сумма сейчас</span><b>{money(base)}</b></div>"
            f"<div><span>Итого сейчас</span><b>{money(total)}</b></div>"
            f"<div><span>Разница</span><b style='color:{'var(--accent)' if total - old_total >= 0 else 'var(--warn)'}'>{money(total - old_total)}</b></div></div>")
    labels = {"added": "добавлено", "removed": "удалено", "changed": "изменено", "same": "без изменений"}
    if cmp_rows:
        body += "<div class='wrap'><table><tr><th>Позиция</th><th>Статус</th><th>Было (кол-во × цена)</th><th>Стало (кол-во × цена)</th></tr>"
        for r in cmp_rows:
            old_s = "—" if r["old_qty"] is None else f"{r['old_qty']:g} × {money(r['old_price'])}"
            new_s = "—" if r["new_qty"] is None else f"{r['new_qty']:g} × {money(r['new_price'])}"
            body += (f"<tr><td>{e(r['name'])}</td><td>{labels.get(r['status'], r['status'])}</td>"
                     f"<td>{old_s}</td><td>{new_s}</td></tr>")
        body += "</table></div>"
    else:
        body += "<p class='empty'>Позиций нет ни в версии, ни сейчас.</p>"
    body += "</div>"
    return render("quote", oid=oid, quote_html=body)

@app.route("/notifications/digest/send", methods=["POST"])
@manager_only
def digest_send():
    ok, errors = send_digest()
    if ok: flash("Сводка отправлена" + (f". Ошибки других каналов: {'; '.join(errors)}" if errors else ""))
    elif errors: flash("Сводка не отправлена: " + "; ".join(errors))
    else: flash("Каналы не настроены: заполните Telegram или почту в настройках")
    return redirect(request.referrer or url_for("notifications_page"))

@app.route("/orders/print")
@manager_only
def orders_print():
    ids = [int(x) for x in (request.args.get("ids") or "").split(",") if x.strip().isdigit()][:100]
    if not ids:
        flash("Не выбрано ни одного заказа"); return redirect(url_for("index"))
    marks = ",".join("?" for _ in ids)
    rows = db().execute(
        f"SELECT o.*, c.name cname, c.phone cphone, c.email cemail FROM orders o "
        f"LEFT JOIN clients c ON c.id=o.client_id WHERE o.id IN ({marks}) "
        "ORDER BY o.deadline IS NULL, o.deadline, o.id", ids).fetchall()
    names = {u["id"]: u["full_name"] for u in db().execute("SELECT id, full_name FROM users")}
    e = _html.escape
    parts = [f"<div class='actions no-print'><button onclick='window.print()'>🖨 Печать / PDF</button> "
             f"<a href='{url_for('index')}' style='margin-left:10px'>← К заказам</a></div>"]
    for o in rows:
        paid = order_paid(o["id"])
        debt = float(o["amount"] or 0) - paid
        tasks = tasks_for(o["id"])
        cl_name = o["cname"] or o["client"] or "Клиент не указан"
        checks = checklist_rows(o["id"])
        cdone, ctotal = checklist_progress(checks)
        parts.append("<div class='pr-card'>"
            f"<h2>Заказ №{o['id']} — {e(o['title'] or '')}</h2>"
            f"<p><b>Клиент:</b> {e(cl_name)}"
            + (f" · {e(o['cphone'])}" if o["cphone"] else "") + (f" · {e(o['cemail'])}" if o["cemail"] else "")
            + f"<br><b>Статус:</b> {e(o['status'] or '')} · <b>Срок:</b> {e(fmt_date(o['deadline']))}"
            f" · <b>Исполнитель:</b> {e(names.get(o['assignee_id']) or '—')}"
            f"<br><b>Сумма:</b> {money(o['amount'] or 0)} · <b>Оплачено:</b> {money(paid)} · <b>Остаток:</b> {money(debt)}</p>")
        if o["description"]:
            parts.append(f"<p style='white-space:pre-wrap'><b>Описание:</b> {e(o['description'])}</p>")
        if tasks:
            parts.append("<p><b>Задачи:</b></p><ul>" + "".join(
                f"<li>{e(t['title'])} — {e(t['status'] or '')}"
                + (f" (до {e(fmt_date(t['due']))})" if t["due"] else "") + "</li>" for t in tasks) + "</ul>")
        if checks:
            parts.append(f"<p><b>Готовность:</b> {cdone}/{ctotal}</p>")
        parts.append("</div>")
    if not rows:
        parts.append("<p>Заказы не найдены.</p>")
    css = ("body{max-width:none;margin:20px auto;max-width:900px;background:#fff}"
           ".pr-card{border:1px solid #bbb;border-radius:8px;padding:14px 16px;margin:0 0 14px;break-inside:avoid}"
           ".pr-card h2{margin:0 0 6px;font-size:18px}.actions{margin-bottom:14px}"
           "@media print{body>p:first-of-type,h1,.no-print{display:none}body{margin:0;max-width:none}"
           ".pr-card{border:1px solid #999}}")
    return simple_page(f"Печать заказов ({len(rows)})", "".join(parts), css)

@app.route("/order/<int:oid>/doc/<kind>")
@manager_only
def doc_tpl_page(oid, kind):
    if kind not in orders_features.DOC_TPL_DEFAULTS: abort(404)
    o = get_order(oid)
    st = load_settings()
    tpl = st.get("DOC_TPL_" + kind.upper()) or orders_features.DOC_TPL_DEFAULTS[kind]
    info = company_info()
    cl = get_client(o["client_id"]) if o["client_id"] else None
    items, base, total, disc = quote_totals(o)
    amt = total if items else float(o["amount"] or 0)
    paid = order_paid(oid)
    if kind == "invoice":
        number = quote_number(o)
    else:
        number = o["act_no"] or o["quote_no"] or str(o["id"])
    reqs = " · ".join(x for x in (
        ("ИНН " + info["inn"]) if info["inn"] else "", info["addr"], info["phone"], info["email"], info["bank"]) if x)
    values = {
        "company": info["name"] or "Исполнитель",
        "requisites": reqs or "—",
        "client": cl["name"] if cl else (o["client"] or "—"),
        "client_phone": (cl["phone"] if cl and cl["phone"] else ""),
        "client_email": (cl["email"] if cl and cl["email"] else ""),
        "order": o["id"], "title": o["title"] or "",
        "date": date.today().strftime("%d.%m.%Y"),
        "number": number,
        "deadline": fmt_date(o["deadline"]) if o["deadline"] else "по согласованию",
        "amount": money(amt), "paid": money(paid), "debt": money(max(0.0, amt - paid)),
        "items": orders_features.render_items_text(items),
        "terms": info["terms"] or "по согласованию",
        "sign": info["sign"] or info["name"] or "________________",
    }
    text = orders_features.render_doc_template(tpl, values)
    body = (f"<div class='actions no-print'><button onclick='window.print()'>🖨 Печать / PDF</button> "
            f"<a href='{url_for('order', oid=oid)}' style='margin-left:10px'>← К заказу</a></div>"
            f"<div class='doc-paper'><pre>{_html.escape(text)}</pre></div>")
    css = ("body{background:#fff;max-width:none;margin:0}"
           ".actions{max-width:800px;margin:16px auto 12px}"
           ".doc-paper{background:#fff;color:#111;padding:24px;max-width:800px;margin:0 auto;border:1px solid #ddd}"
           "pre{white-space:pre-wrap;font:14px/1.55 'Times New Roman',serif;margin:0}"
           "@media print{body>p:first-of-type,h1,.no-print{display:none}"
           "body{background:#fff}.doc-paper{border:0;margin:0;max-width:none;padding:0}}")
    return simple_page(f"{orders_features.DOC_TPL_LABELS[kind]} по заказу №{oid}", body, css)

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
    agenda = []
    for o in rows:
        if o["status"] == "Выполнен" or not o["deadline"]: continue
        try: d = date.fromisoformat(o["deadline"])
        except ValueError: continue
        if d <= today + timedelta(days=7): agenda.append((d, "order", o))
    for t in tasks:
        if not t["due"]: continue
        try: d = date.fromisoformat(t["due"])
        except ValueError: continue
        if d <= today + timedelta(days=7): agenda.append((d, "task", t))
    agenda.sort(key=lambda x: x[0])
    if agenda:
        body += "<div class='calwrap'><h2>Просрочено и на 7 дней вперёд</h2><table><tr><th>Срок</th><th>Что</th><th>Статус</th></tr>"
        for d, typ, it in agenda[:40]:
            late = d < today
            cls = "due late" if late else "due soon"
            if typ == "order":
                body += (f"<tr><td class='{cls}' style='white-space:nowrap'>{d.strftime('%d.%m.%Y')}</td>"
                         f"<td><a href='{url_for('order', oid=it['id'])}'>№{it['id']} {_html.escape(it['title'])}</a></td>"
                         f"<td class='mute'>{_html.escape(it['status'] or '')}</td></tr>")
            else:
                body += (f"<tr><td class='{cls}' style='white-space:nowrap'>{d.strftime('%d.%m.%Y')}</td>"
                         f"<td><a href='{url_for('order', oid=it['order_id'])}#sec-tasks'>☑ {_html.escape(it['title'])} (заказ №{it['order_id']})</a></td>"
                         f"<td class='mute'>{_html.escape(it['status'] or '')}</td></tr>")
        body += "</table></div>"
    body += ("<div class='calwrap calmtable'><table class='cal'><tr>" + "".join(f"<th>{d}</th>" for d in ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")) + "</tr><tr>")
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
    wd = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
    days_items = []
    for dnum in sorted(set(list(by_day.keys()) + list(tby_day.keys()))):
        cell_date = date(first.year, first.month, int(dnum))
        items = ""
        if kind != "tasks":
            for o in by_day.get(int(dnum), []):
                late = cell_date < today and o["status"] != "Выполнен"
                items += (f"<a class='ev{' late' if late else ''}' href='{url_for('order', oid=o['id'])}'>"
                          f"<em class='evn'>№{o['id']}</em>{_html.escape(o['title'])}"
                          + (f"<span>{_html.escape(names.get(o['assignee_id'], ''))}</span>" if o['assignee_id'] else "") + "</a>")
        if kind != "orders":
            for t in tby_day.get(int(dnum), []):
                items += (f"<a class='tk{' late' if cell_date < today else ''}' href='{url_for('order', oid=t['order_id'])}#sec-tasks'>"
                          f"<em class='evn'>☑ №{t['order_id']}</em>{_html.escape(t['title'])}</a>")
        add2 = (f"<a class='cal-add-inline' href='{url_for('index', d=cell_date.isoformat())}'>+ новый заказ на этот день</a>") if is_mgr() else ""
        days_items.append(f"<div class='cal-day{' today' if cell_date == today else ''}'><div class='cal-date'><b>{cell_date.strftime('%d.%m')}</b>{wd[cell_date.weekday()]}</div><div class='cal-items'>{items}{add2}</div></div>")
    body += "<div class='calwrap cal-list'><h2>Сроки по дням</h2>"
    body += "".join(days_items) if days_items else "<p class='mute' style='margin:0'>В этом месяце сроков и задач нет.</p>"
    body += "</div>"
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
    body = orders_reports.build_reports_html(db(), dfrom, dto, hourly_rate(), money,
                                              lambda oid: url_for("order", oid=oid), _html.escape)
    body += orders_reports.build_forecast_html(db(), money, _html.escape, rate=hourly_rate())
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

NAV_SEARCH = [
    ("Заказы", "/", "раздел"), ("Сегодня и просрочки", "/today", "раздел"),
    ("Доска заказов", "/board", "раздел"), ("Календарь сроков", "/calendar", "раздел"),
    ("Задачи", "/tasks", "раздел"), ("Архив", "/archive", "раздел"),
    ("Портфолио", "/portfolio", "раздел"), ("Клиенты", "/clients", "раздел"),
    ("Постоянные клиенты", "/clients?regular=1", "раздел"), ("Отчёты", "/reports", "раздел"),
    ("Документы и долги", "/documents", "раздел"), ("Услуги и цены", "/services", "раздел"),
    ("Загрузка сотрудников", "/workload", "раздел"), ("Шаблоны заказов", "/templates", "раздел"),
    ("Импорт и выгрузка", "/import", "раздел"), ("Корзина", "/trash", "раздел"),
    ("Журнал изменений", "/audit", "раздел"), ("Сотрудники", "/users", "раздел"),
    ("Снимки (резервные копии)", "/backups", "раздел"), ("Вход и 2FA", "/security", "раздел"),
    ("Диагностика файлов", "/diagnostics", "раздел"), ("Настройки", "/settings", "раздел"),
    ("Общие настройки", "/settings/general", "настройки"), ("Настройки уведомлений", "/settings/notifications", "настройки"),
    ("Шаблоны сообщений", "/settings/messages", "настройки"),
    ("Реквизиты и шаблоны документов", "/settings/docs", "настройки"),
    ("Приём заявок", "/settings/intake", "настройки"), ("Обновление программы", "/update", "раздел"),
    ("ИИ-агент", "/agent", "раздел"),
]
NAV_SEARCH_MGR_ONLY = {"/clients", "/clients?regular=1", "/reports", "/documents", "/templates",
                       "/import", "/trash", "/audit", "/users", "/backups", "/security", "/diagnostics",
                       "/settings", "/settings/general", "/settings/notifications", "/settings/messages",
                       "/settings/docs", "/settings/intake", "/update"}

@app.route("/api/search")
def api_search():
    if not getattr(g, "user", None): return {"items": []}
    q = (request.args.get("q") or "").strip()
    if len(q) < 2: return {"items": []}
    search_reindex()
    items = search_rows(q, 12)
    ql = q.lower()
    nav = []
    for label, url_, hint in NAV_SEARCH:
        if url_ in NAV_SEARCH_MGR_ONLY and not is_mgr(): continue
        if ql in label.lower() or ql in hint.lower() or (len(ql) >= 3 and ql in url_.lower()):
            nav.append({"label": label, "hint": hint, "url": url_})
    if is_mgr():
        like = f"%{q}%"
        for u in db().execute("SELECT id,full_name FROM users WHERE full_name LIKE ? LIMIT 3", (like,)).fetchall():
            items.append({"label": u["full_name"], "hint": "сотрудник", "url": url_for("users")})
    return {"items": (nav[:6] + items)[:14]}

# --- бэкап: проверка и облачная копия ---
def verify_backup(p):
    return orders_backup.verify_backup(p)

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
    if status == "Отправлено" and (o["quote_status"] or "Черновик") != "Отправлено":
        quote_snapshot(oid, "Отправлено клиенту")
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
    """Отправка в Telegram через бота. -> (успех, текст ошибки). Нужен числовой chat_id."""
    token = (token or cfg("TELEGRAM_BOT_TOKEN", "") or load_settings().get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (chat_id or "").strip()
    if not token: return False, "не задан токен бота (Настройки → Уведомления)"
    if not re.fullmatch(r"-?\d{5,20}", chat_id): return False, "не указан числовой chat_id"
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

def tg_code(o):
    """Короткий код привязки чата клиента к заказу (защищает от чужих /start)."""
    key = app.secret_key if isinstance(app.secret_key, bytes) else str(app.secret_key).encode("utf-8")
    return hmac.new(key, f"tg:{o['id']}:{o['share_token'] or ''}".encode("utf-8"), hashlib.sha256).hexdigest()[:10]

def tg_link_url(o):
    """Ссылка «Открыть бота» для клиента, если задано имя бота и есть ссылка заказа."""
    user = (load_settings().get("TELEGRAM_BOT_USERNAME") or cfg("TELEGRAM_BOT_USERNAME", "") or "").strip().lstrip("@")
    if not user or not re.fullmatch(r"[A-Za-z0-9_]{3,64}", user): return ""
    tok = ensure_share_token(o["id"])
    if not tok: return ""
    oo = db().execute("SELECT * FROM orders WHERE id=?", (o["id"],)).fetchone()
    return f"https://t.me/{user}?start=o{oo['id']}-{tg_code(oo)}"

def client_tg_start(msg):
    """Обрабатывает /start o<id>-<код> от клиента: привязывает чат к заказу. True, если сообщение наше."""
    text = (msg.get("text") or "").strip()
    m = re.fullmatch(r"/start(?:@\w+)?\s+o(\d+)-([0-9a-f]{6,32})", text)
    if not m: return False
    chat = str((msg.get("chat") or {}).get("id") or "")
    oid = int(m.group(1))
    o = db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if not chat or not o or not hmac.compare_digest(m.group(2), tg_code(o)):
        telegram_send(chat, "Ссылка для подключения устарела или неверна. Попросите студию прислать новую.")
        return True
    db().execute("INSERT OR IGNORE INTO client_tg_links(order_id,client_id,chat_id,created) VALUES(?,?,?,?)",
                 (oid, o["client_id"], chat, iso_now())); db().commit()
    link = public_base() + url_for("client_view", token=ensure_share_token(oid))
    telegram_send(chat, f"Здравствуйте! Вы подключены к заказу №{oid} «{o['title']}». "
                        f"Сюда будут приходить сообщения о его статусе. Файлы и согласование: {link}")
    audit("tg_link", "order", oid, note=f"чат {chat}")
    return True

def tg_order_chats(oid):
    return [r["chat_id"] for r in db().execute("SELECT chat_id FROM client_tg_links WHERE order_id=? ORDER BY created", (oid,)).fetchall()]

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
    link = public_base() + url_for("client_view", token=ensure_share_token(o["id"]))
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
    tg_chat = val if (channel == "tg" and re.fullmatch(r"-?\d{5,20}", (val or "").strip())) else ""
    if channel == "tg" and not tg_chat:
        linked = tg_order_chats(oid)
        tg_chat = linked[0] if linked else ""
    if channel == "tg" and tg_chat:
        ok2, err2 = telegram_send(tg_chat, text)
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
    tg_chat = val if (channel == "tg" and re.fullmatch(r"-?\d{5,20}", (val or "").strip())) else ""
    if channel == "tg" and not tg_chat:
        linked = tg_order_chats(oid)
        tg_chat = linked[0] if linked else ""
    if channel == "tg" and tg_chat:
        ok2, err2 = telegram_send(tg_chat, body)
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
                  followups=followup_clients() if is_mgr() else [],
                  repeat=repeat_reminders() if is_mgr() else [],
                  names={u["id"]: u["full_name"] for u in db().execute("SELECT id, full_name FROM users")})

@app.route("/board")
def board_page():
    where, args = ("1=1", []) if can_view_all() else ("assignee_id=?", [g.user["id"]])
    rows = db().execute(f"SELECT * FROM orders WHERE archived=0 AND {where} ORDER BY deadline IS NULL, deadline, id DESC", args).fetchall()
    cols = {s: [o for o in rows if o["status"] == s] for s in STATUSES}
    return render("board", cols=cols, statuses=STATUSES, move_statuses=(STATUSES if is_mgr() else EXECUTOR_STATUSES), today_iso=date.today().isoformat(),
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
        if client_tg_start(msg):                        # клиент открыл бота по ссылке из заказа
            return {"ok": True, "client_link": True}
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

# --- онлайн-оплата через ЮKassa (автоматическое подтверждение) ---
def yookassa_configured():
    shop = (load_settings().get("YOOKASSA_SHOP_ID") or cfg("YOOKASSA_SHOP_ID", "") or "").strip()
    key = (load_settings().get("YOOKASSA_SECRET_KEY") or cfg("YOOKASSA_SECRET_KEY", "") or "").strip()
    return bool(shop and key)

def yk_http(method, path, payload=None):
    """Запрос к API ЮKassa. Возвращает словарь ответа. Ошибку поднимает наружу."""
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
    shop = (load_settings().get("YOOKASSA_SHOP_ID") or cfg("YOOKASSA_SHOP_ID", "") or "").strip()
    key = (load_settings().get("YOOKASSA_SECRET_KEY") or cfg("YOOKASSA_SECRET_KEY", "") or "").strip()
    base = (cfg("YOOKASSA_API_URL", "https://api.yookassa.ru/v3") or "https://api.yookassa.ru/v3").rstrip("/")
    url = base + path
    headers = {"Authorization": "Basic " + base64.b64encode(f"{shop}:{key}".encode("utf-8")).decode("ascii"),
               "Content-Type": "application/json", "Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Idempotence-Key"] = secrets.token_hex(12)
    req = Request(url, data=data, method=method, headers=headers)
    try:
        with urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except HTTPError as e:
        try: desc = json.loads(e.read().decode("utf-8")).get("description") or ""
        except Exception: desc = ""
        raise RuntimeError(f"ЮKassa ответила ошибкой {e.code}: {desc or e.reason}")

def yk_create_payment(o, amount, return_url):
    """Создаёт платёж в ЮKassa, сохраняет его и возвращает адрес страницы оплаты."""
    payload = {"amount": {"value": f"{float(amount):.2f}", "currency": "RUB"},
               "capture": True, "description": f"Заказ №{o['id']} {o['title'] or ''}".strip()[:128],
               "confirmation": {"type": "redirect", "return_url": return_url},
               "metadata": {"order_id": str(o["id"])}}
    res = yk_http("POST", "/payments", payload)
    pid = str(res.get("id") or "")
    conf = res.get("confirmation") or {}
    url = str(conf.get("confirmation_url") or conf.get("url") or "")
    if not pid or not url:
        raise RuntimeError("ЮKassa не вернула ссылку на оплату")
    db().execute("INSERT INTO online_payments(order_id,provider,payment_id,amount,status,created,url,kind) "
                 "VALUES(?,?,?,?,?,?,?,?)", (o["id"], "yookassa", pid, float(amount), str(res.get("status") or "pending"),
                 iso_now(), url, "redirect"))
    db().commit()
    audit("pay_online_new", "order", o["id"], None, amount, note=f"ЮKassa {pid}")
    return url, pid

def online_payment_apply(row, status):
    """Применяет статус платежа. При succeeded добавляет оплату в заказ ровно один раз."""
    status = str(status or "")
    if status == "succeeded":
        if row["status"] != "succeeded":
            exists = db().execute("SELECT 1 FROM payments WHERE order_id=? AND note LIKE ?",
                                  (row["order_id"], f"%{row['payment_id']}%")).fetchone()
            if not exists:
                db().execute("INSERT INTO payments(order_id,amount,note,who,created) VALUES(?,?,?,?,?)",
                             (row["order_id"], float(row["amount"] or 0),
                              f"онлайн: ЮKassa {row['payment_id']}", "ЮKassa", iso_now()))
                audit("payment_online", "order", row["order_id"], None, float(row["amount"] or 0),
                      note=f"ЮKassa {row['payment_id']}")
                o = db().execute("SELECT * FROM orders WHERE id=?", (row["order_id"],)).fetchone()
                if o: push(f"💳 Оплата {money(row['amount'])} через ЮKassa по заказу №{o['id']} «{o['title']}»")
            db().execute("UPDATE online_payments SET status='succeeded', paid_at=? WHERE id=?", (iso_now(), row["id"]))
            db().commit()
            touch(row["order_id"])
            return True
        return False
    db().execute("UPDATE online_payments SET status=? WHERE id=? AND status<>'succeeded'", (status, row["id"],))
    db().commit()
    return False

def yk_sync_payments(oid=None):
    """Проверяет незавершённые онлайн-платежи через API. -> (изменено, ошибки)."""
    if not yookassa_configured(): return 0, ["ЮKassa не настроена"]
    sql = "SELECT * FROM online_payments WHERE provider='yookassa' AND status IN ('pending','waiting_for_capture')"
    args = []
    if oid is not None:
        sql += " AND order_id=?"; args.append(oid)
    changed, errors = 0, []
    for row in db().execute(sql, args).fetchall():
        try:
            res = yk_http("GET", "/payments/" + str(row["payment_id"]))
            if online_payment_apply(row, res.get("status")):
                changed += 1
        except Exception as e:
            errors.append(str(e)[:200])
    return changed, errors

@app.route("/pay/yookassa/callback", methods=["GET", "POST"])
def yk_callback():
    """Уведомление ЮKassa. Телу запроса не доверяем: статус перепроверяется через API."""
    if request.method == "GET":
        return {"ok": True, "hint": "webhook ЮKassa: payment.succeeded / payment.canceled"}
    if not rate_limit("yk_cb", 120, 600):
        return {"ok": False}, 429
    data = request.get_json(silent=True) or {}
    obj = data.get("object") or {}
    pid = str(obj.get("id") or "")
    if not pid:
        return {"ok": False, "error": "нет id платежа"}, 400
    row = db().execute("SELECT * FROM online_payments WHERE provider='yookassa' AND payment_id=?", (pid,)).fetchone()
    if not row:
        return {"ok": True, "ignored": True}
    try:
        if not yookassa_configured(): raise RuntimeError("ЮKassa не настроена")
        res = yk_http("GET", "/payments/" + pid)
        online_payment_apply(row, res.get("status"))
    except Exception as e:
        log.warning("ЮKassa callback: %s", e)
        return {"ok": False, "error": str(e)[:200]}, 502
    return {"ok": True}

@app.route("/pay/<token>/yookassa", methods=["POST"])
def pay_yk_start(token):
    o = db().execute("SELECT * FROM orders WHERE pay_token=?", (token,)).fetchone() or abort(404)
    if pay_token_expired(o):
        return simple_page("Ссылка устарела", "<p>Срок ссылки на оплату истёк. Попросите студию прислать новую ссылку.</p>")
    if not yookassa_configured():
        return simple_page("Оплата", "<p>Онлайн-оплата пока не подключена.</p>")
    amount = order_debt(o) or float(o["amount"] or 0)
    raw = (request.form.get("amount") or "").strip().replace(",", ".")
    if raw:
        try:
            part = round(float(raw), 2)
            if 0 < part <= amount: amount = part
        except ValueError:
            pass
    if amount <= 0:
        return simple_page("Оплата", "<p>Заказ уже оплачен. Спасибо!</p>")
    if not rate_limit("pay_yk", 15, 600):
        return simple_page("Оплата", "<p>Слишком много попыток. Попробуйте позже.</p>")
    back = public_base() + url_for("pay_page", token=token) + "?check=1"
    try:
        url, _pid = yk_create_payment(o, amount, back)
    except Exception as e:
        log.warning("ЮKassa: %s", e)
        return simple_page("Оплата", f"<p>Не удалось начать онлайн-оплату: {_html.escape(str(e))}</p>"
                                     f"<p><a href='{url_for('pay_page', token=token)}'>Назад</a></p>")
    return redirect(url)

@app.route("/order/<int:oid>/pay_check", methods=["POST"])
@manager_only
def order_pay_check(oid):
    get_order(oid)
    changed, errors = yk_sync_payments(oid)
    if changed: flash(f"Онлайн-оплата подтверждена: {changed} платеж(ей) добавлено в заказ")
    elif errors: flash("Не удалось проверить оплату: " + "; ".join(errors[:2]))
    else: flash("Новых подтверждённых онлайн-платежей нет")
    return redirect(url_for("order", oid=oid) + "#paybox-" + str(oid))

def pay_cabinet_link(o):
    """Ссылка «Вернуться в личный кабинет» для страницы оплаты, если кабинет у клиента есть."""
    if not o["client_id"]: return ""
    c = db().execute("SELECT * FROM clients WHERE id=?", (o["client_id"],)).fetchone()
    if not c or portal_state(c) != "ok": return ""
    return (f"<p style='text-align:center;margin-top:18px'>"
            f"<a href='{url_for('client_portal', token=c['portal_token'])}'>&larr; Вернуться в личный кабинет</a></p>")

@app.route("/pay/<token>")
def pay_page(token):
    o = db().execute("SELECT * FROM orders WHERE pay_token=?", (token,)).fetchone() or abort(404)
    if pay_token_expired(o):
        return simple_page("Ссылка устарела", "<p>Срок ссылки на оплату истёк. Попросите студию прислать новую ссылку.</p>")
    log_share(o, "pay_open", o["pay_token"])
    if yookassa_configured() and (request.args.get("check") or db().execute(
            "SELECT 1 FROM online_payments WHERE order_id=? AND status IN ('pending','waiting_for_capture')",
            (o["id"],)).fetchone()):
        try: yk_sync_payments(o["id"]); o = db().execute("SELECT * FROM orders WHERE id=?", (o["id"],)).fetchone()
        except Exception: pass
    debt = order_debt(o) or float(o["amount"] or 0)
    amount = debt
    partial = False
    raw = (request.args.get("amount") or "").strip().replace(",", ".")
    if raw:
        try:
            part = round(float(raw), 2)
            if 0 < part < debt:
                amount, partial = part, True
        except ValueError:
            pass
    amount_input = (f"<input type='hidden' name='amount' value='{amount:.2f}'>" if partial else "")
    link = pay_link_url(o, amount)
    cl = get_client(o["client_id"]) if o["client_id"] else None
    paid = float(order_paid(o["id"]) or 0)
    body = (f"<p><b>Заказ №{o['id']}</b> · {_html.escape(o['title'])}</p>"
            f"<p>К оплате: <b style='font-size:22px'>{money(amount)}</b>"
            + (f" <span class='mute'>(оплачено {money(paid)} из {money(o['amount'] or 0)})</span>" if paid else "")
            + (f" <span class='mute'>· частичная оплата, остаток {money(debt)}</span>" if partial else "")
            + "</p>")
    if yookassa_configured() and amount > 0:
        body += (f"<form method='post' action='{url_for('pay_yk_start', token=token)}' style='margin:14px 0'>"
                 f"{amount_input}"
                 f"<button class='paybtn' style='border:0;cursor:pointer;font:inherit;font-weight:600'>Оплатить картой {money(amount)}</button>"
                 "<p class='mute' style='margin:6px 0 0'>Оплата через ЮKassa. Подтверждение придёт автоматически.</p></form>")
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
             f"{amount_input}"
             f"<button>Я оплатил(а) {money(amount)}</button></form>"
             "<p class='mute'>Студия получит уведомление и подтвердит платёж.</p>")
    body += pay_cabinet_link(o)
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
    raw = (request.form.get("amount") or "").strip().replace(",", ".")
    if raw:
        try:
            part = round(float(raw), 2)
            if 0 < part <= amount: amount = part
        except ValueError:
            pass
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
    log_share(o, "pay_report", o["pay_token"])
    return simple_page("Спасибо", f"<p>Спасибо! Мы получили сообщение об оплате {money(amount)}. "
                                    f"Студия свяжется с вами, если понадобится уточнение.</p>" + pay_cabinet_link(o))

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
    dest = str(load_settings().get("BACKUP_CLOUD_DIR") or cfg("BACKUP_CLOUD_DIR", "") or "").strip()
    orders_backup.offsite_copy(zip_path, dest)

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
    """Сообщение клиенту при смене статуса: почта и привязанный Telegram (если включено в настройках)."""
    on, statuses = auto_notify_enabled()
    if not on or not new or new == old or new not in statuses: return
    cl = get_client(o["client_id"]) if o["client_id"] else None
    tpl = message_templates(o)
    if new == "На проверке":
        text = tpl.get("approve") or ""
    elif new == "Выполнен":
        text = tpl.get("ready") or ""
    else:
        text = ""
    if not text:
        text = f"Здравствуйте! Статус заказа №{o['id']} «{o['title']}»: {new}."
    for chat in tg_order_chats(o["id"]):
        try:
            ok, err = telegram_send(chat, text)
            db().execute("INSERT INTO client_outbox(order_id,client_id,channel,event,status,error,created,who,subject,body) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?)", (o["id"], o["client_id"], "tg", "auto:" + new,
                         "ok" if ok else "error", err, iso_now(), "автоматически",
                         f"Заказ №{o['id']}: {o['title']}", text)); db().commit()
        except Exception: pass
    if not cl or not (cl["email"] or "").strip(): return
    try: client_notify(o, "auto:" + new, text, "email")
    except Exception: pass

# --- команды Telegram-бота (через тот же вебхук) ---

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
    last = db().execute("SELECT title, link FROM notifications WHERE user_id=? AND read=0 ORDER BY id DESC LIMIT 1",
                        (g.user["id"],)).fetchone()
    return {"n": n, "title": last["title"] if last else "", "link": last["link"] if last else ""}

# ---------- оформление ----------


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
WINDOW_TITLE = "OrdersPanel"     # заголовок окна программы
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
    if hand_over_to_installed(): return                  # лишняя копия из папки данных не работает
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
            api = JsApi()
            win = wv.create_window(WINDOW_TITLE, url, width=1280, height=820, min_size=(900, 600),
                                   frameless=True, easy_drag=False, background_color="#232629", js_api=api)
            win.events.maximized += lambda: setattr(api, "_max", True)
            win.events.restored += lambda: setattr(api, "_max", False)
            win.events.shown += lambda: round_window_corners(win)
            wv.start()
            return
        try: webbrowser.open(url)
        except Exception: pass
        return
    init_db(); cleanup_old_logs(); remote_update_check(); threading.Thread(target=auto_update_loop, daemon=True).start(); threading.Thread(target=auto_backup, daemon=True).start(); threading.Thread(target=scheduled_backup_loop, daemon=True).start(); start_archive_scheduler(); start_file_sync(); threading.Thread(target=reminder_loop, daemon=True).start(); threading.Thread(target=deadline_reminder_loop, daemon=True, name="deadline-remind").start(); threading.Thread(target=imap_loop, daemon=True).start(); threading.Thread(target=maintenance_loop, daemon=True).start()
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
        tunnel_autostart()
        app.run(host=host, port=port, debug=False)
        return

    from werkzeug.serving import make_server              # отдельное окно без браузера
    srv = make_server(host, port, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try: webview.settings["ALLOW_DOWNLOADS"] = True      # скачивание файлов с диалогом сохранения
    except Exception: pass
    api = JsApi()
    win = webview.create_window(WINDOW_TITLE, url, width=1280, height=820, min_size=(900, 600),
                                js_api=api, frameless=True, easy_drag=False, background_color="#232629")
    win.events.maximized += lambda: setattr(api, "_max", True)
    win.events.restored += lambda: setattr(api, "_max", False)
    win.events.shown += lambda: round_window_corners(win)
    tunnel_autostart()
    webview.start()                                       # вернётся, когда окно закроют
    try: stop_tunnel()
    except Exception: pass
    try: srv.shutdown()
    except Exception: pass
    if FROZEN:                                            # сразу завершаем процесс: без зависших потоков окна,
        for s in (sys.stdout, sys.stderr):                # чтобы временную папку _MEI можно было удалить
            try: s.flush()
            except Exception: pass
        os._exit(0)


def self_check_cli():
    """python app.py --self-check: проверка базы и последнего снимка без запуска сервера."""
    print(f"OrdersPanel {APP_VERSION}")
    print(f"Хранилище: {STORAGE_ROOT}")
    ok = True
    try:
        init_db()
        with app.app_context():
            qc = db().execute("PRAGMA quick_check(1)").fetchone()[0]
            print("База данных:", "целая" if qc == "ok" else f"ошибка: {qc}")
            ok = ok and qc == "ok"
            if qc == "ok":
                print("Заказов в базе:", db().execute("SELECT COUNT(*) FROM orders").fetchone()[0])
    except Exception as e:
        print("База данных: ошибка —", e); ok = False
    try:
        zips = sorted(BACKUP_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True) if BACKUP_DIR.exists() else []
    except OSError:
        zips = []
    if zips:
        v, why = orders_backup.verify_backup(zips[0])
        print("Последний снимок:", zips[0].name, "—", "целый" if v else f"ошибка: {why}")
        ok = ok and v
    else:
        print("Последний снимок: снимков нет")
    print("Итог:", "всё в порядке" if ok else "есть проблемы")
    return 0 if ok else 1

orders_archive.configure(db=db, kv_get=kv_get, kv_set=kv_set, iso_now=iso_now, actor=actor,
                         audit=audit, storage_root=STORAGE_ROOT, order_base=order_base,
                         resolve_root=resolve_root, parse_iso=parse_iso)

if __name__ == "__main__":
    try:
        if "--self-check" in sys.argv:
            sys.exit(self_check_cli())
        main()
    except Exception:
        import traceback; report_error(traceback.format_exc())
