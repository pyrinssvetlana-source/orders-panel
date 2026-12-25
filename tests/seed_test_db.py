"""Готовит тестовую базу для проверки в CI.

Запускается до тестов. Нужен менеджер с id=1 и заказ id=2, потому что
проверки открывают эти страницы. Рабочие данные не затрагиваются:
база создаётся в STORAGE_ROOT, в CI это временная папка.
"""
import sys
from pathlib import Path

# Консоль Windows/CI может быть в cp1252 — выводим UTF-8, чтобы не падать на кириллице.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import os

# Защита реальных данных: тестовая база создаётся только во временной папке STORAGE_ROOT.
_root = (os.environ.get("STORAGE_ROOT") or "").strip()
if not _root:
    raise SystemExit("ОТКАЗ: задайте STORAGE_ROOT на временную папку (например: export STORAGE_ROOT=$(mktemp -d)). "
                     "Без этого тестовая база попала бы в рабочие данные.")
_p = Path(_root)
if not _p.is_absolute():
    raise SystemExit("ОТКАЗ: STORAGE_ROOT должен быть абсолютным путём к временной папке.")
if str(_p).replace("\\", "/").lower().startswith("j:/"):
    raise SystemExit("ОТКАЗ: STORAGE_ROOT указывает на рабочий диск J: — тесты не должны менять реальные данные.")
if (_p / "orders.db").exists() and not (_p / ".test_storage").exists():
    raise SystemExit("ОТКАЗ: в STORAGE_ROOT уже есть база без маркера тестового хранилища — похоже на рабочие данные. "
                     "Укажите пустую временную папку.")
_p.mkdir(parents=True, exist_ok=True)
(_p / ".test_storage").write_text("временное тестовое хранилище\n", encoding="utf-8")

import app as appmod


def main():
    appmod.init_db()
    with appmod.app.app_context():
        db = appmod.db()
        if not db.execute("SELECT 1 FROM users WHERE id=1").fetchone():
            db.execute(
                "INSERT INTO users(id, username, full_name, password_hash, role) "
                "VALUES(1, 'admin', 'Администратор', ?, 'manager')",
                (appmod.generate_password_hash("Пароль123"),),
            )
        if not db.execute("SELECT 1 FROM clients LIMIT 1").fetchone():
            db.execute(
                "INSERT INTO clients(name, phone, email, created) VALUES(?,?,?,?)",
                ("Тестовый клиент", "+70000000000", "test@example.com", appmod.now()),
            )
        db.commit()
        cid = db.execute("SELECT id FROM clients ORDER BY id LIMIT 1").fetchone()[0]
        if not db.execute("SELECT 1 FROM orders WHERE id=2").fetchone():
            db.execute(
                "INSERT INTO orders(id, title, client, client_id, description, status, folder, created, created_iso, amount) "
                "VALUES(2, 'Тестовый заказ', 'Тестовый клиент', ?, 'Проверка страниц', 'Новый', '', ?, ?, 1000)",
                (cid, appmod.now(), appmod.iso_now()),
            )
            db.commit()
        appmod.init_order_folder(2, "Тестовый заказ")
    print("тестовая база готова:", appmod.DB_PATH)


if __name__ == "__main__":
    main()
