"""Ставит собранную программу в установленную копию — ту, которую запускают ярлык на рабочем
столе и автозапуск Windows: %LOCALAPPDATA%\\Programs\\OrdersPanel\\OrdersPanel.exe.

Запуск:  python deploy.py
Копирует dist\\OrdersPanel.exe и icon.ico в папку установки, перезапускает программу
и проверяет по update_health.json, что новая версия запустилась.
Лишний exe из папки данных %APPDATA%\\OrdersPanel переименовывается в .bak, чтобы его
нельзя было запустить по ошибке.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
SRC = HERE / "dist" / "OrdersPanel.exe"
ICON = HERE / "icon.ico"
LOCAL = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
ROAMING = Path(os.environ.get("APPDATA") or (Path.home() / "AppData/Roaming"))
INSTALL_DIR = LOCAL / "Programs" / "OrdersPanel"
TARGET = INSTALL_DIR / "OrdersPanel.exe"
HEALTH = ROAMING / "OrdersPanel" / "update_health.json"
STRAY = ROAMING / "OrdersPanel" / "OrdersPanel.exe"
DESKTOP_STRAYS = [Path.home() / "Desktop" / "OrdersPanel.exe",
                  Path(os.environ.get("PUBLIC") or r"C:\Users\Public") / "Desktop" / "OrdersPanel.exe"]


def app_version():
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', (HERE / "app.py").read_text(encoding="utf-8"))
    return m.group(1) if m else ""


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def stop_running():
    if os.name != "nt":
        return
    subprocess.run(["taskkill", "/F", "/IM", "OrdersPanel.exe"], capture_output=True)
    time.sleep(2)


def hide_stray_copy():
    """Копии вне папки установки больше не должны запускаться."""
    for stray in [STRAY] + DESKTOP_STRAYS:
        if not stray.is_file():
            continue
        bak = stray.with_name(f"OrdersPanel_old_{time.strftime('%Y%m%d_%H%M%S')}.exe.bak")
        try:
            stray.replace(bak)
            print("лишняя копия убрана:", bak)
        except OSError as e:
            print("не удалось убрать лишнюю копию:", e)


def main():
    if not SRC.is_file():
        print("Нет dist\\OrdersPanel.exe. Сначала соберите программу (PyInstaller).")
        return 1
    want = app_version()
    print("версия в app.py:", want)
    print("собранный exe:", SRC, sha256(SRC)[:12])
    if not (INSTALL_DIR / "installed.flag").is_file():
        print("ВНИМАНИЕ: в папке установки нет installed.flag:", INSTALL_DIR)
        print("Установите программу установщиком OrdersPanelSetup.exe, иначе данные будут лежать рядом с exe.")
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    hide_stray_copy()
    stop_running()
    try:
        shutil.copy2(SRC, TARGET)
        if ICON.is_file():
            shutil.copy2(ICON, INSTALL_DIR / "icon.ico")
    except OSError as e:
        print("ОШИБКА: не удалось скопировать программу:", e)
        return 1
    if sha256(TARGET) != sha256(SRC):
        print("ОШИБКА: установленный exe не совпадает с собранным")
        return 1
    print("установлено:", TARGET)
    try:
        HEALTH.unlink(missing_ok=True)
    except OSError:
        pass
    flags = 0x00000008 if os.name == "nt" else 0      # DETACHED_PROCESS
    subprocess.Popen([str(TARGET)], cwd=str(INSTALL_DIR), creationflags=flags)
    data = None
    deadline = time.time() + 90
    while time.time() < deadline:
        try:
            data = json.loads(HEALTH.read_text(encoding="utf-8"))
            if data.get("version") == want:
                break
        except (OSError, ValueError):
            pass
        time.sleep(1)
    if data and data.get("version") == want:
        print("программа запущена, версия:", data.get("version"), "в", data.get("at"))
        return 0
    print("ОШИБКА: новая версия не отметилась в", HEALTH, "последние данные:", data)
    return 1


if __name__ == "__main__":
    sys.exit(main())
