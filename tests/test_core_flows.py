"""Проверки денег, архива, корзины, миграций, аудита, массовых действий и шаблонов."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import app as appmod


class CoreFlowTests(unittest.TestCase):
    def setUp(self):
        self._ld = os.environ.get("LICENSE_DISABLED")
        os.environ["LICENSE_DISABLED"] = "1"
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET session_epoch=0 WHERE id=1"); appmod.db().commit()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0
        self.created_orders = []
        self.created_templates = []

    def tearDown(self):
        with appmod.app.app_context():
            db = appmod.db()
            for oid in self.created_orders:
                o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
                if o:
                    try: shutil.rmtree(appmod.order_base(o), ignore_errors=True)
                    except Exception: pass
                    for tbl in ("files", "tasks", "payments", "quote_items", "order_costs", "audit",
                                "messages", "client_outbox", "notifications"):
                        try: db.execute(f"DELETE FROM {tbl} WHERE order_id=?", (oid,))
                        except sqlite3.Error: pass
                    db.execute("DELETE FROM orders WHERE id=?", (oid,))
            for tid in self.created_templates:
                db.execute("DELETE FROM order_template_tasks WHERE template_id=?", (tid,))
                db.execute("DELETE FROM order_template_items WHERE template_id=?", (tid,))
                db.execute("DELETE FROM order_templates WHERE id=?", (tid,))
            db.commit()
        if self._ld is None:
            os.environ.pop("LICENSE_DISABLED", None)
        else:
            os.environ["LICENSE_DISABLED"] = self._ld

    def _order(self, title="Тест", **kw):
        with appmod.app.app_context():
            now = appmod.iso_now()
            fields = {"title": title, "status": "Новый", "folder": "", "created": appmod.now(),
                      "created_iso": now, "updated_at": now}
            fields.update(kw)
            cols = ", ".join(fields)
            marks = ", ".join("?" for _ in fields)
            cur = appmod.db().execute(f"INSERT INTO orders({cols}) VALUES({marks})", list(fields.values()))
            appmod.db().commit()
            oid = cur.lastrowid
        self.created_orders.append(oid)
        return oid

    # ---- деньги ----
    def test_quote_totals_and_discount(self):
        oid = self._order("КП-тест", quote_discount=10)
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)", (oid, "Услуга", 2, 1000))
            db.execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)", (oid, "Печать", 1, 500.5))
            db.commit()
            o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            items, base, total, disc = appmod.quote_totals(o)
            self.assertEqual(len(items), 2)
            self.assertEqual(base, 2500.5)
            self.assertEqual(disc, 10)
            self.assertEqual(total, 2250.45)

    def test_order_margin_counts_time_and_costs(self):
        oid = self._order("Маржа-тест", amount=10000)
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("INSERT INTO tasks(order_id,title,status,timer_seconds) VALUES(?,?,?,?)", (oid, "Работа", "Выполнена", 3600))
            db.execute("INSERT INTO order_costs(order_id,title,amount) VALUES(?,?,?)", (oid, "Печать", 1500))
            db.commit()
        old = appmod.load_settings
        appmod.load_settings = lambda: {"HOURLY_RATE": "2000"}
        try:
            with appmod.app.app_context():
                o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
                m = appmod.order_margin(o)
            self.assertEqual(m["time_cost"], 2000)
            self.assertEqual(m["extra"], 1500)
            self.assertEqual(m["cost"], 3500)
            self.assertEqual(m["margin"], 6500)
        finally:
            appmod.load_settings = old

    def test_payment_and_paid_sum(self):
        oid = self._order("Оплата-тест", amount=1000)
        r1 = self.client.post(f"/order/{oid}/payment", data={"amount": "600,50", "note": "аванс"})
        r2 = self.client.post(f"/order/{oid}/payment", data={"amount": "399,50"})
        self.assertEqual(r1.status_code, 302); self.assertEqual(r2.status_code, 302)
        with appmod.app.app_context():
            self.assertEqual(appmod.order_paid(oid), 1000.0)

    # ---- архив и корзина ----
    def test_archive_and_restore_order(self):
        oid = self._order("Архив-тест")
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            appmod.init_order_folder(oid, "Архив-тест")
            folder = appmod.db().execute("SELECT folder FROM orders WHERE id=?", (oid,)).fetchone()[0]
            f = appmod.STORAGE_ROOT / folder / "материалы" / "файл.txt"
            f.parent.mkdir(parents=True, exist_ok=True); f.write_text("данные", encoding="utf-8")
            appmod.archive_order(oid, "manual")
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            self.assertEqual(o["archived"], 1)
            self.assertFalse((appmod.STORAGE_ROOT / folder).exists())
            self.assertTrue((appmod.order_base(o) / "материалы" / "файл.txt").exists())
            appmod.restore_order(oid)
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            self.assertEqual(o["archived"], 0)
            self.assertTrue((appmod.STORAGE_ROOT / folder / "материалы" / "файл.txt").exists())

    def test_trash_move_and_restore(self):
        oid = self._order("Корзина-тест")
        with appmod.app.app_context():
            appmod.init_order_folder(oid, "Корзина-тест")
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            folder = appmod.kind_dir(o, "material")
            p = folder / "удалённый.txt"; p.write_text("текст", encoding="utf-8")
            cur = appmod.db().execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                                      (oid, "material", p.name, p.stat().st_size, appmod.now()))
            fid = cur.lastrowid; appmod.db().commit()
            self.assertTrue(appmod.trash_move({"id": fid, "order_id": oid, "kind": "material", "name": p.name, "size": 5}, p))
            self.assertFalse(p.exists())
            appmod.db().execute("DELETE FROM files WHERE id=?", (fid,)); appmod.db().commit()
            tid = appmod.db().execute("SELECT id FROM trash WHERE order_id=? ORDER BY id DESC LIMIT 1", (oid,)).fetchone()[0]
        r = self.client.post(f"/trash/{tid}/restore")
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            row = appmod.db().execute("SELECT * FROM files WHERE order_id=? AND name=?", (oid, p.name)).fetchone()
            self.assertIsNotNone(row)
            self.assertTrue((folder / row["name"]).exists())
            self.assertIsNone(appmod.db().execute("SELECT 1 FROM trash WHERE id=?", (tid,)).fetchone())

    # ---- миграция старой базы ----
    def test_migration_adds_new_columns_and_tables(self):
        old_db = appmod.DB_PATH
        tmp = Path(tempfile.mkdtemp()) / "old.db"
        try:
            con = sqlite3.connect(tmp)
            con.executescript("""
                CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password_hash TEXT, role TEXT);
                CREATE TABLE orders(id INTEGER PRIMARY KEY, title TEXT NOT NULL, client TEXT, description TEXT,
                    deadline TEXT, status TEXT, folder TEXT NOT NULL DEFAULT '', created TEXT, assignee_id INTEGER, share_token TEXT);
                CREATE TABLE clients(id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT, email TEXT, notes TEXT,
                    regular INTEGER DEFAULT 0, photo TEXT, folder TEXT, created TEXT);
                CREATE TABLE files(id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, uploaded TEXT);
                CREATE TABLE tasks(id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL, title TEXT NOT NULL, description TEXT,
                    assignee_id INTEGER, due TEXT, status TEXT, priority INTEGER, created TEXT, updated TEXT, created_by INTEGER);
                CREATE TABLE agent_runs(id INTEGER PRIMARY KEY, order_id INTEGER, status TEXT, error TEXT);
                CREATE TABLE agent_samples(id INTEGER PRIMARY KEY, status TEXT, error TEXT);
                CREATE TABLE client_outbox(id INTEGER PRIMARY KEY, order_id INTEGER);
                CREATE TABLE audit(id INTEGER PRIMARY KEY, at TEXT, action TEXT, entity TEXT, entity_id INTEGER, new_value TEXT);
                INSERT INTO users(id, username, password_hash, role) VALUES(1, 'admin', 'x', 'manager');
                INSERT INTO orders(id, title, created) VALUES(1, 'Старый заказ', '01.12.2025 10:00');
            """)
            con.commit(); con.close()
            appmod.DB_PATH = tmp
            appmod.init_db()
            con = sqlite3.connect(tmp)
            ocols = [r[1] for r in con.execute("PRAGMA table_info(orders)")]
            for c in ("archived", "keep", "amount", "quote_no", "created_iso", "pay_token_at"):
                self.assertIn(c, ocols, c)
            self.assertIsNotNone(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='order_template_tasks'").fetchone())
            self.assertIsNotNone(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='order_templates'").fetchone())
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], appmod.SCHEMA_VERSION)
            self.assertGreaterEqual(con.execute("SELECT COUNT(*) FROM schema_log").fetchone()[0], 1)
            con.close()
        finally:
            appmod.DB_PATH = old_db
            shutil.rmtree(tmp.parent, ignore_errors=True)

    # ---- потерянные файлы ----
    def test_lost_files_detects_record_without_disk_file(self):
        oid = self._order("Потерянный-файл")
        with appmod.app.app_context():
            appmod.init_order_folder(oid, "Потерянный-файл")
            db = appmod.db()
            db.execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                       (oid, "material", "нет-на-диске.txt", 1, appmod.now()))
            db.commit()
            lost = appmod.lost_files()
            self.assertTrue(any(x["order_id"] == oid and x["name"] == "нет-на-диске.txt" for x in lost))
            o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            p = appmod.kind_dir(o, "material") / "нет-на-диске.txt"
            p.write_text("есть", encoding="utf-8")
            lost2 = appmod.lost_files()
            self.assertFalse(any(x["order_id"] == oid and x["name"] == "нет-на-диске.txt" for x in lost2))

    # ---- журнал изменений ----
    def test_order_edit_logs_changed_fields(self):
        oid = self._order("До правки", deadline="2030-01-01")
        r = self.client.post(f"/order/{oid}/edit", data={
            "title": "После правки", "description": "новое описание", "deadline": "2030-02-02",
            "status": "В работе", "assignee": "", "client_id": "", "source": "", "repeat_days": "0"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            rows = appmod.db().execute(
                "SELECT action, old_value, new_value, note FROM audit WHERE entity='order' AND entity_id=? ORDER BY id",
                (oid,)).fetchall()
        notes = {r["note"] for r in rows if r["action"] == "edit"}
        self.assertIn("название", notes)
        self.assertIn("срок", notes)
        self.assertIn("описание", notes)
        self.assertTrue(any(r["action"] == "status" and r["new_value"] == "В работе" for r in rows))
        html = self.client.get(f"/audit?entity=order&eid={oid}").get_data(as_text=True)
        self.assertIn("После правки", html)

    # ---- массовые действия ----
    def test_bulk_status_assign_deadline_archive(self):
        o1 = self._order("Массовый 1")
        o2 = self._order("Массовый 2")
        with appmod.app.app_context():
            appmod.init_order_folder(o1, "Массовый 1")
            appmod.init_order_folder(o2, "Массовый 2")
        d = (date.today() + timedelta(days=5)).isoformat()
        r = self.client.post("/orders/bulk", data={"ids": [str(o1), str(o2)], "action": "status", "status": "В работе"})
        self.assertEqual(r.status_code, 302)
        r = self.client.post("/orders/bulk", data={"ids": [str(o1), str(o2)], "action": "deadline", "new_deadline": d})
        self.assertEqual(r.status_code, 302)
        r = self.client.post("/orders/bulk", data={"ids": [str(o2)], "action": "assign", "assignee": "1"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            db = appmod.db()
            rows = {o["id"]: o for o in db.execute("SELECT * FROM orders WHERE id IN (?,?)", (o1, o2))}
            self.assertEqual(rows[o1]["status"], "В работе")
            self.assertEqual(rows[o1]["deadline"], d)
            self.assertEqual(rows[o2]["assignee_id"], 1)
            self.assertEqual(rows[o1]["assignee_id"], None)
            n = db.execute("SELECT COUNT(*) FROM audit WHERE entity='order' AND entity_id IN (?,?) AND note LIKE '%массово%'", (o1, o2)).fetchone()[0]
            self.assertGreaterEqual(n, 4)
        r = self.client.post("/orders/bulk", data={"ids": [str(o1)], "action": "archive"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            self.assertEqual(appmod.db().execute("SELECT archived FROM orders WHERE id=?", (o1,)).fetchone()[0], 1)

    # ---- шаблоны ----
    def test_save_order_as_template_and_apply(self):
        oid = self._order("Шаблонный заказ", description="описание шаблона", client_id=None,
                          deadline="2030-03-01")
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("INSERT INTO tasks(order_id,title,description,status,priority) VALUES(?,?,?,?,?)",
                       (oid, "Проверить макет", "до печати", "Новая", 2))
            db.execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)", (oid, "Дизайн", 1, 5000))
            db.commit()
        r = self.client.post(f"/order/{oid}/template", data={"name": "Шаблон тест"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            tid = appmod.db().execute("SELECT id FROM order_templates WHERE name='Шаблон тест' ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.created_templates.append(tid)
        html = self.client.get("/templates").get_data(as_text=True)
        self.assertIn("Шаблон тест", html)
        self.assertIn("1 задач", html)
        r = self.client.post(f"/template/{tid}/apply")
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            new_id = appmod.db().execute("SELECT id FROM orders WHERE title='Шаблонный заказ' ORDER BY id DESC LIMIT 1").fetchone()[0]
            if new_id != oid:
                self.created_orders.append(new_id)
            tasks = appmod.db().execute("SELECT * FROM tasks WHERE order_id=?", (new_id,)).fetchall()
            items = appmod.db().execute("SELECT * FROM quote_items WHERE order_id=?", (new_id,)).fetchall()
            self.assertEqual([t["title"] for t in tasks], ["Проверить макет"])
            self.assertEqual(tasks[0]["priority"], 2)
            self.assertEqual([(i["name"], i["qty"], i["price"]) for i in items], [("Дизайн", 1, 5000)])
            self.assertEqual(appmod.db().execute("SELECT description FROM orders WHERE id=?", (new_id,)).fetchone()[0], "описание шаблона")

    # ---- дашборд: нагрузка и просрочки ----
    def test_dashboard_has_workload_and_overdue(self):
        old = (date.today() - timedelta(days=3)).isoformat()
        oid = self._order("Просроченный-тест", deadline=old, assignee_id=1)
        html = self.client.get("/dashboard").get_data(as_text=True)
        self.assertIn("Нагрузка исполнителей", html)
        self.assertIn("Просроченные заказы", html)
        self.assertIn("Просроченный-тест", html)

    # ---- модуль форматирования ----
    def test_format_module_functions(self):
        import orders_format
        self.assertEqual(orders_format.fmt_date("2026-12-10"), "10.12.2026")
        self.assertEqual(orders_format.parse_money("1 234,567"), 1234.57)
        self.assertEqual(orders_format.human(2048), "2.0 КБ")
        self.assertEqual(orders_format.fmt_time(3661), "01:01:01")


if __name__ == "__main__":
    unittest.main()
