"""Готовит папку updates/ для раздачи обновления (на сайт или в сетевую папку).
Запуск:  python make_update.py "Что нового в этой версии"
Версия берётся из APP_VERSION в app.py. Если рядом есть dist\\OrdersPanel.exe, он тоже попадёт в обновление."""
import hashlib, json, re, shutil, sys
from pathlib import Path

here = Path(__file__).resolve().parent
ver = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', (here / "app.py").read_text(encoding="utf-8")).group(1)
out = here / "updates"; out.mkdir(exist_ok=True)
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
m = {"version": ver, "notes": " ".join(sys.argv[1:]), "script": "app.py"}
shutil.copy(here / "app.py", out / "app.py"); m["script_sha256"] = sha(out / "app.py")
exe = here / "dist" / "OrdersPanel.exe"
if exe.exists():
    shutil.copy(exe, out / "OrdersPanel.exe"); m["exe"] = "OrdersPanel.exe"; m["exe_sha256"] = sha(exe)
(out / "version.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"Готово: {out}  (версия {ver}). Выложите содержимое папки и укажите путь/адрес version.json в UPDATE_SOURCE.")
