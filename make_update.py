"""Готовит папку updates/ для раздачи обновления (на сайт или в сетевую папку).
Запуск:  python make_update.py "Что нового в этой версии"
Версия берётся из APP_VERSION в app.py. Если рядом есть dist\\OrdersPanel.exe, он тоже попадёт в обновление."""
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
exes = [p for p in (here / "dist" / "OrdersPanel.exe", here / "dist_new" / "OrdersPanel.exe") if p.exists()]
exe = max(exes, key=lambda p: p.stat().st_mtime) if exes else None
if exe:
    shutil.copy(exe, out / "OrdersPanel.exe")
    m["exe"] = "OrdersPanel.exe"
    m["exe_sha256"] = sha(out / "OrdersPanel.exe")
    print(f"exe: {exe}")
(out / "version.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
# копия рядом с exe: UPDATE_SOURCE=updates работает без абсолютных путей
also = here / "dist" / "updates"
if (here / "dist").is_dir():
    also.mkdir(parents=True, exist_ok=True)
    for name in ("app.py", "version.json") + ((m["exe"],) if m.get("exe") else ()):
        shutil.copy2(out / name, also / name)
    print(f"копия рядом с программой: {also}")
print(f"Готово: {out}  (версия {ver}). В config.txt укажите UPDATE_SOURCE=updates.")
