"""HTTPS-адрес для установки PWA на телефон (Android и iPhone).

Браузер предлагает «Установить приложение» только для HTTPS-адреса (или localhost).
Адрес http://192.168.x.x:5000 для установки не подходит, хотя панель по нему открывается.

Скрипт поднимает бесплатный HTTPS-туннель (без регистрации) к уже запущенной программе
и печатает адрес вида https://имя.trycloudflare.com — открывайте его на телефоне.

По умолчанию используется localhost.run: ничего скачивать не нужно, работает через
встроенный в Windows ssh. Если ваша сеть не пропускает адреса *.lhr.life, запустите
с ключом --cloudflare: тогда берётся туннель Cloudflare (cloudflared, ~55 МБ один раз).

Запуск: start_https.bat (или python https_tunnel.py [порт] [--cloudflare]).
Пока это окно открыто — адрес работает; закрыли окно — адрес перестал работать.
"""
import atexit
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
APP_DATA = Path(os.environ.get("APPDATA") or (Path.home() / ".config")) / "OrdersPanel"
TOOLS = BASE / "tools"
EXE = TOOLS / "cloudflared.exe"
CF_URL_RE = re.compile(r"https://[a-z0-9][a-z0-9-]*\.trycloudflare\.com")
LHR_URL_RE = re.compile(r"https://[a-z0-9][a-z0-9.-]*\.lhr\.life")
CF_MIRROR = "https://ghfast.top/https://github.com/cloudflare/cloudflared/releases/download/2026.12.0/cloudflared-windows-amd64.exe"
CF_OFFICIAL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"


def say(text=""):
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"), flush=True)


def data_root():
    """Та же папка данных, что у программы: %APPDATA%/OrdersPanel или папка программы."""
    try:
        if (BASE / "installed.flag").is_file() or not os.access(str(BASE), os.W_OK):
            return APP_DATA
    except OSError:
        pass
    return BASE


def tunnel_file():
    return data_root() / "tunnel.json"


def save_tunnel(url):
    """Запоминает адрес: страница «Приложение на телефон» покажет его и QR-код."""
    try:
        d = data_root()
        d.mkdir(parents=True, exist_ok=True)
        tunnel_file().write_text(json.dumps({"url": url, "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                                            ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def clear_tunnel():
    try:
        tunnel_file().unlink(missing_ok=True)
    except OSError:
        pass


def config_port():
    try:
        for line in (BASE / "config.txt").read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("PORT="):
                return int(re.sub(r"\D", "", line.split("=", 1)[1]) or 5000)
    except Exception:
        pass
    return 5000


def looks_like_app(port):
    """На этом ли порту работает именно эта программа, а не чужой сервер."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/manifest.webmanifest", timeout=1.5) as r:
            if r.status != 200:
                return False
            data = json.loads(r.read().decode("utf-8", "replace"))
            return "аказ" in (data.get("name", "") + data.get("short_name", ""))
    except Exception:
        return False


def find_port(explicit):
    if explicit:
        return explicit if looks_like_app(explicit) else None
    start = config_port()
    for port in range(start, start + 21):
        if looks_like_app(port):
            return port
    return None


def resolves(host):
    try:
        socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        return True
    except OSError:
        return False


def download(url, path):
    tmp = path.with_suffix(".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as r, tmp.open("wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(1024 * 256)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total:
                    sys.stdout.write(f"\r  скачано {done // 1048576} из {total // 1048576} МБ")
                    sys.stdout.flush()
        say()
        tmp.replace(path)
        return True
    except Exception as e:
        tmp.unlink(missing_ok=True)
        say(f"  не удалось: {e}")
        return False


def ensure_cloudflared():
    if EXE.exists() and EXE.stat().st_size > 10_000_000:
        return True
    TOOLS.mkdir(parents=True, exist_ok=True)
    say("Скачиваю cloudflared.exe (один раз, ~55 МБ)...")
    for url in (CF_MIRROR, CF_OFFICIAL):
        if download(url, EXE):
            return True
    say(f"Скачайте вручную: {CF_OFFICIAL}")
    say(f"и положите файл как: {EXE}")
    return False


def check_url(url):
    """Самопроверка: манифест и service worker должны отдаваться по HTTPS."""
    ok = True
    for path in ("/manifest.webmanifest", "/sw.js"):
        try:
            with urllib.request.urlopen(url + path, timeout=20) as r:
                ctype = r.headers.get("Content-Type", "")
                say(f"  проверка {path}: {r.status} {ctype}")
                if r.status != 200:
                    ok = False
        except Exception as e:
            say(f"  проверка {path}: ошибка {e}")
            ok = False
    return ok


def print_url(url, provider, port):
    save_tunnel(url)
    say()
    say("=" * 62)
    say(f"HTTPS-адрес (действует, пока открыто это окно):")
    say(f"  {url}")
    say("=" * 62)
    say(f"Программа: http://127.0.0.1:{port} (через туннель {provider})")
    say("На телефоне откройте этот адрес, войдите в программу, затем:")
    say("  Android: меню Chrome (⋮) -> «Установить приложение»")
    say("  iPhone:  «Поделиться» -> «На экран «Домой»»")
    say("При новом запуске адрес будет другим: приложение на телефоне придётся")
    say("поставить заново. Не закрывайте это окно, пока пользуетесь туннелем.")
    say()


def run_cloudflare(port):
    if not ensure_cloudflared():
        return 2
    say(f"Поднимаю туннель Cloudflare к порту {port}...")
    proc = subprocess.Popen(
        [str(EXE), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1,
    )
    url = None
    try:
        for line in proc.stdout:
            line = line.rstrip()
            if url is None:
                m = CF_URL_RE.search(line)
                if m:
                    url = m.group(0)
                    host = url.split("//", 1)[1]
                    if not resolves(host):
                        say()
                        say(f"Адрес создан: {url}")
                        say("НО: DNS вашей сети не находит это имя (блокирует *.trycloudflare.com).")
                        say("Варианты: 1) на телефоне включите мобильный интернет вместо Wi-Fi;")
                        say("2) Android: Настройки -> Сеть -> Частный DNS -> dns.google;")
                        say("3) запустите start_https.bat без ключа (localhost.run).")
                        return 3
                    print_url(url, "Cloudflare", port)
                    check_url(url)
            elif "level=error" in line and "context deadline" not in line:
                say("cloudflared: " + line)
        proc.wait()
        say(f"\nТуннель остановлен (код {proc.returncode}).")
        return 0
    except KeyboardInterrupt:
        say("\nОстанавливаю туннель...")
        return 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


def find_ssh():
    found = shutil.which("ssh")
    if found:
        return found
    for p in (Path(r"C:\Windows\System32\OpenSSH\ssh.exe"),):
        if p.exists():
            return str(p)
    return None


def run_localhost_run(port):
    ssh = find_ssh()
    if not ssh:
        say("Не найден ssh.exe (Windows 10/11 ставит его в C:\\Windows\\System32\\OpenSSH).")
        return 2
    say(f"Поднимаю туннель localhost.run к порту {port}...")
    proc = subprocess.Popen(
        [ssh, "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=15",
         "-o", "ServerAliveInterval=20", "-o", "ExitOnForwardFailure=yes",
         "-R", f"80:127.0.0.1:{port}", "nokey@localhost.run"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1,
    )
    url = None
    try:
        for line in proc.stdout:
            line = line.rstrip()
            if url is None:
                m = LHR_URL_RE.search(line)
                if m:
                    url = m.group(0)
                    host = url.split("//", 1)[1]
                    if not resolves(host):
                        say(f"Адрес создан, но DNS сети не находит его: {url}")
                        return 3
                    print_url(url, "localhost.run", port)
                    check_url(url)
                elif "connect_to" in line and "failed" in line:
                    say(line)
                    say("Туннель не смог подключиться к программе - она запущена?")
            elif "connect_to" in line and "failed" in line:
                say(line)
        proc.wait()
        say(f"\nТуннель остановлен (код {proc.returncode}).")
        return 0
    except KeyboardInterrupt:
        say("\nОстанавливаю туннель...")
        return 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


def main():
    atexit.register(clear_tunnel)
    clear_tunnel()
    args = [a for a in sys.argv[1:] if a != "--cloudflare"]
    cloudflare = "--cloudflare" in sys.argv[1:]
    explicit = next((int(a) for a in args if a.isdigit()), None)
    port = find_port(explicit)
    if not port:
        say("Не нашёл запущенную «Панель заказов» на 127.0.0.1.")
        say("Сначала запустите саму программу, затем снова start_https.bat.")
        return 1
    return run_cloudflare(port) if cloudflare else run_localhost_run(port)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:
        say(f"Ошибка: {e}")
        sys.exit(1)
