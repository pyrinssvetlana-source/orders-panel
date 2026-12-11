"""Готовит папку updates/ для раздачи обновления (на сайт или в сетевую папку).
Запуск:  python make_update.py "Что нового в этой версии"
Версия берётся из APP_VERSION в app.py. Если рядом есть dist\\OrdersPanel.exe или
dist\\OrdersPanelSetup.exe, они тоже попадут в обновление.
"""
import hashlib, json, re, shutil, sys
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

(out / "version.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
# копия рядом с exe: UPDATE_SOURCE=updates работает без абсолютных путей
also = here / "dist" / "updates"
if (here / "dist").is_dir():
    also.mkdir(parents=True, exist_ok=True)
    for name in ("app.py", "version.json") + tuple(m[k] for k in ("exe", "setup") if m.get(k)):
        shutil.copy2(out / name, also / name)
    print(f"копия рядом с программой: {also}")
print(f"Готово: {out}  (версия {ver}). В config.txt укажите UPDATE_SOURCE=updates.")
