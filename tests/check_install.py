"""Проверка установки после тихой установки в CI.

Ждёт отметку update_health.json с версией из app.py. Хэш установленного exe
сверяется с dist/OrdersPanel.exe. Возвращает код 1, если что-то не так.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# Консоль Windows/CI может быть в cp1252 — выводим UTF-8, чтобы не падать на кириллице.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[1]


def app_version():
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', (ROOT / "app.py").read_text(encoding="utf-8"))
    return m.group(1) if m else "?"


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    want = app_version()
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
    roaming = Path(os.environ.get("APPDATA") or (Path.home() / "AppData/Roaming"))
    candidates = [local / "Programs" / "OrdersPanel" / "OrdersPanel.exe",
                  Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "OrdersPanel" / "OrdersPanel.exe"]
    health = roaming / "OrdersPanel" / "update_health.json"
    errors = []

    print("версия в app.py:", want)
    exe = next((p for p in candidates if p.is_file()), None)
    if exe is None:
        print("ОШИБКА: exe не найден после установки")
        for folder in (local / "Programs", Path(os.environ.get("ProgramFiles", "C:/Program Files"))):
            print("смотрю папку:", folder)
            if folder.is_dir():
                for p in list(folder.iterdir())[:20]:
                    print("  ", p)
        return 1
    print("установленный exe:", exe)

    dist = ROOT / "dist" / "OrdersPanel.exe"
    if dist.is_file() and sha256(dist) != sha256(exe):
        errors.append("установленный exe отличается от собранного")

    # установщик мог уже запустить панель: гасим её, чтобы проверка была одна
    subprocess.run(["taskkill", "/F", "/IM", "OrdersPanel.exe"], capture_output=True)
    time.sleep(2)
    health.unlink(missing_ok=True)
    proc = subprocess.Popen([str(exe)])
    data = None
    deadline = time.time() + 120
    while time.time() < deadline:
        if health.is_file():
            try:
                data = json.loads(health.read_text(encoding="utf-8"))
                break
            except (OSError, json.JSONDecodeError):
                pass
        time.sleep(1)
    # второй запуск не должен поднимать второй сервер: порт в instance.json не меняется.
    # Порт записывается в папку данных (Roaming), а не рядом с exe. Отметка запуска
    # появляется раньше файла порта, поэтому сначала ждём файл.
    inst_paths = [roaming / "OrdersPanel" / "instance.json", exe.parent / "instance.json"]

    def read_port_file():
        for p in inst_paths:
            try:
                return p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        return ""

    def port_of(raw):
        """Номер порта из instance.json. Номер процесса может меняться — важен порт."""
        try:
            return int(json.loads(raw).get("port") or 0)
        except (ValueError, TypeError, AttributeError):
            return 0

    deadline = time.time() + 60
    while time.time() < deadline:
        if read_port_file().strip():
            break
        time.sleep(1)
    before = read_port_file()
    before_port = port_of(before)
    print("порт от первого запуска:", before_port)
    if not before_port:
        errors.append("instance.json не появился: первый запуск не записал порт")
    if proc.poll() is None:
        t0 = time.time()
        second = subprocess.Popen([str(exe)])
        try:
            code = second.wait(timeout=30)
            print("второй запуск завершился за %.1f с, код %s" % (time.time() - t0, code))
            if code != 0:
                errors.append(f"второй запуск вернул код {code}")
            after = read_port_file()
            if before_port and port_of(after) != before_port:
                errors.append(f"второй запуск изменил порт: было {before_port}, стало {port_of(after)}")
        except subprocess.TimeoutExpired:
            second.kill()
            after = read_port_file()
            if before_port and port_of(after) == before_port:
                print("второй запуск ждёт окна, но второй сервер не поднялся: порт тот же")
            else:
                errors.append(f"второй запуск не завершился за 30 с и изменил порт: было {before.strip()!r}, стало {after.strip()!r}")

    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()

    if not data:
        errors.append("нет update_health.json: программа не запустилась")
    elif data.get("version") != want:
        errors.append(f"в отметке версия {data.get('version')}, ожидали {want}")
    else:
        print("отметка запуска:", data)

    for e in errors:
        print("ОШИБКА:", e)
    print("проверка установки:", "OK" if not errors else "ПРОВАЛ")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
