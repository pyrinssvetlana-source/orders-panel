"""Готовит папку updates/ для раздачи обновления (на сайт или в сетевую папку).
Запуск:  python make_update.py "Что нового в этой версии"
Версия берётся из APP_VERSION в app.py. Если рядом есть dist\\OrdersPanel.exe или
dist\\OrdersPanelSetup.exe, они тоже попадут в обновление.
Дополнительные модули (orders_*.py) копируются в обновление и перечисляются в version.json
в поле files вместе с контрольными суммами.
"""
import base64, hashlib, json, os, re, shutil, sys
from pathlib import Path

# Консоль Windows/CI может быть в cp1251/cp1252 — выводим UTF-8, чтобы не падать на кириллице.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

here = Path(__file__).resolve().parent
ver_match = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', (here / "app.py").read_text(encoding="utf-8"))
if not ver_match:
    raise SystemExit("APP_VERSION не найдена в app.py")
ver = ver_match.group(1)
out = here / "updates"; out.mkdir(exist_ok=True)
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
m = {"version": ver, "notes": " ".join(sys.argv[1:]), "script": "app.py"}
shutil.copy(here / "app.py", out / "app.py")
m["script_sha256"] = sha(out / "app.py")

# Дополнительные модули: orders_*.py рядом с app.py
extra_names = sorted(p.name for p in here.glob("orders_*.py") if p.is_file())
if extra_names:
    m["files"] = {}
    for name in extra_names:
        shutil.copy(here / name, out / name)
        m["files"][name] = sha(out / name)
        print(f"модуль: {name}")

# берём самую свежую сборку: dist (рабочая копия) или dist_new (сборка, пока рабочая копия запущена)
for field, name in (("exe", "OrdersPanel.exe"), ("setup", "OrdersPanelSetup.exe")):
    found = [p for p in (here / "dist" / name, here / "dist_new" / name) if p.exists()]
    if not found:
        continue
    src = max(found, key=lambda p: p.stat().st_mtime)
    shutil.copy(src, out / name)
    m[field] = name
    m[field + "_sha256"] = sha(out / name)
    print(f"{field}: {src}")

# Подпись манифеста Ed25519. Ключ и пароль есть только у вендора.
# Закрытый ключ: keygen/keys/update_private.pem (в CI — из секрета ORDERS_PANEL_KEY_PEM).
# Пароль (если есть): переменная окружения ORDERS_PANEL_KEY_PASSWORD.
priv_path = here / "keygen" / "keys" / "update_private.pem"
priv_pw = os.environ.get("ORDERS_PANEL_KEY_PASSWORD", "")
if priv_path.is_file():
    try:
        from cryptography.hazmat.primitives import serialization
        priv = serialization.load_pem_private_key(priv_path.read_bytes(),
                                                  password=priv_pw.encode("utf-8") if priv_pw else None)
        raw = json.dumps({k: v for k, v in m.items() if k != "sig"},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        m["sig"] = base64.urlsafe_b64encode(priv.sign(raw)).rstrip(b"=").decode("ascii")
        print("version.json подписан")
    except Exception as e:
        print(f"подпись не добавлена: {e}")
else:
    print("подпись не добавлена: нет файла keygen/keys/update_private.pem")

(out / "version.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
# копия рядом с exe: UPDATE_SOURCE=updates работает без абсолютных путей
also = here / "dist" / "updates"
if (here / "dist").is_dir():
    also.mkdir(parents=True, exist_ok=True)
    for name in ("app.py", "version.json") + tuple(extra_names) + tuple(m[k] for k in ("exe", "setup") if m.get(k)):
        shutil.copy2(out / name, also / name)
    print(f"копия рядом с программой: {also}")
print(f"Готово: {out}  (версия {ver}). В config.txt укажите UPDATE_SOURCE=updates.")
