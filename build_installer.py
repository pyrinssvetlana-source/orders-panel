"""Собирает установщик OrdersPanelSetup.exe через Inno Setup 6.

Запуск: python build_installer.py
Нужен готовый dist/OrdersPanel.exe (его собирает PyInstaller).
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Консоль Windows/CI может быть в cp1252 — выводим UTF-8, чтобы не падать на кириллице.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
EXE = HERE / "dist" / "OrdersPanel.exe"
ISS = HERE / "installer" / "OrdersPanel.iss"
OUT = HERE / "dist" / "OrdersPanelSetup.exe"

ISCC_CANDIDATES = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
]


def find_iscc():
    found = shutil.which("ISCC")
    if found:
        return Path(found)
    for p in ISCC_CANDIDATES:
        if p.is_file():
            return p
    import glob
    for pattern in (r"C:\Program Files*\Inno Setup*\ISCC.exe", r"C:\InnoSetup\ISCC.exe"):
        for hit in sorted(glob.glob(pattern), reverse=True):
            if Path(hit).is_file():
                return Path(hit)
    return None


def app_version():
    src = (HERE / "app.py").read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', src)
    if not m:
        raise SystemExit("не найдена APP_VERSION в app.py")
    return m.group(1)


def main():
    if not EXE.is_file():
        print("Нет dist\\OrdersPanel.exe. Сначала соберите программу (PyInstaller).")
        return 1
    iscc = find_iscc()
    if not iscc:
        print("Не найден Inno Setup 6 (ISCC.exe).")
        print("Установите: winget install -e --id JRSoftware.InnoSetup")
        return 1
    ver = app_version()
    OUT.unlink(missing_ok=True)
    cmd = [str(iscc), f"/DMyAppVersion={ver}", "/Qp", str(ISS)]
    print("Сборка установщика:", " ".join(cmd))
    rc = subprocess.call(cmd, cwd=str(HERE))
    if rc != 0:
        print(f"ISCC завершился с ошибкой (код {rc}).")
        return rc
    if not OUT.is_file():
        print("Установщик не появился:", OUT)
        return 1
    print("Готово:", OUT, f"({OUT.stat().st_size // 1024} КБ, версия {ver})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
