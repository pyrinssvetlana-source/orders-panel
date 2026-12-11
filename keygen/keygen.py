"""Генератор лицензионных ключей OrdersPanel (запускается только вендором).

Использование:
  python keygen/keygen.py --init --password "пароль"   # первый запуск: создаёт пару ключей
  python keygen/keygen.py --machine "ID" --days 30 --password "пароль"

Приватный ключ хранится в keygen/keys/private.pem (НЕ коммитить).
Публичный ключ печатается при --init для вставки в app.py (LICENSE_PUBLIC_KEY_B64).
"""
import argparse
import base64
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

KEYS_DIR = Path(__file__).resolve().parent / "keys"


def _b64url(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def init_keys(password):
    KEYS_DIR.mkdir(parents=True, exist_ok=True)
    private_key = ed25519.Ed25519PrivateKey.generate()
    priv_bytes = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.BestAvailableEncryption(password.encode("utf-8")),
    )
    (KEYS_DIR / "private.pem").write_bytes(priv_bytes)
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    (KEYS_DIR / "public.pem").write_bytes(pub_pem)
    pub_raw = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    print("Ключи созданы в", KEYS_DIR)
    print("PUBLIC_KEY_B64 (вставьте в app.py):")
    print(base64.b64encode(pub_raw).decode("ascii"))


def gen_key(machine, days, password):
    priv_bytes = (KEYS_DIR / "private.pem").read_bytes()
    private_key = serialization.load_pem_private_key(priv_bytes, password=password.encode("utf-8"))
    now = datetime.now()
    expiry = (now + timedelta(days=int(days))).date().isoformat()
    payload = {
        "v": 2,
        "expiry": expiry,
        "machine": machine,
        "issued": now.isoformat(timespec="seconds"),
        "days": int(days),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = private_key.sign(raw)
    return "OPS2-" + _b64url(raw) + "." + _b64url(sig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", action="store_true", help="создать пару ключей")
    ap.add_argument("--machine", help="идентификатор машины клиента")
    ap.add_argument("--days", type=int, default=30, help="срок подписки в днях")
    ap.add_argument("--password", required=True, help="пароль приватного ключа")
    args = ap.parse_args()

    if args.init:
        init_keys(args.password)
        return

    if not args.machine:
        print("Укажите --machine", file=sys.stderr)
        sys.exit(2)
    if not (KEYS_DIR / "private.pem").is_file():
        print("Сначала выполните --init", file=sys.stderr)
        sys.exit(2)
    key = gen_key(args.machine, args.days, args.password)
    print(key)


if __name__ == "__main__":
    main()
