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
