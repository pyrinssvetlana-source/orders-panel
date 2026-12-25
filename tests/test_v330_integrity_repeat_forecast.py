"""3.30: проверка целостности, повторные заказы, защита данных и прогноз месяца."""
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

import app as appmod
import orders_reports

ROOT = Path(__file__).resolve().parents[1]


class IntegrityRepeatForecastTests(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("LICENSE_DISABLED", "STORAGE_ROOT")}
        os.environ["LICENSE_DISABLED"] = "1"
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET session_epoch=0 WHERE id=1"); appmod.db().commit()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0
        self.orders, self.clients = [], []

    def tearDown(self):
        with appmod.app.app_context():
            db = appmod.db()
            for oid in self.orders:
                o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
                if o:
                    try: shutil.rmtree(appmod.order_base(o), ignore_errors=True)
                    except Exception: pass
                    for t in ("files", "file_versions", "quote_items", "payments", "online_payments",
                              "audit", "share_access", "agent_runs", "tasks"):
                        try: db.execute(f"DELETE FROM {t} WHERE order_id=?", (oid,))
                        except Exception: pass
                    db.execute("DELETE FROM orders WHERE id=?", (oid,))
            for cid in self.clients:
                db.execute("DELETE FROM clients WHERE id=?", (cid,))
            for k in ("integrity_report", "repeat_snooze"):
                db.execute("DELETE FROM kv WHERE key=?", (k,))
            db.commit()
        for k, v in self._env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v

    def _order(self, title="Заказ", status="Новый", cid=None, **kw):
        with appmod.app.app_context():
            now = appmod.iso_now()
            f = {"title": title, "status": status, "folder": "", "created": appmod.now(),
                 "created_iso": now, "updated_at": now, "client_id": cid}
            if status == "Выполнен":
                f["completed_at"] = now
            f.update(kw)
            cur = appmod.db().execute(f"INSERT INTO orders({', '.join(f)}) VALUES({', '.join('?' for _ in f)})",
                                      list(f.values()))
            appmod.db().commit()
            oid = cur.lastrowid
        self.orders.append(oid)
        with appmod.app.app_context():
            appmod.init_order_folder(oid, title)
        return oid

    def _client(self, name="Клиент"):
        with appmod.app.app_context():
            cid = appmod.db().execute("INSERT INTO clients(name,created) VALUES(?,?)",
                                      (name, appmod.now())).lastrowid
            appmod.db().commit()
        self.clients.append(cid)
        return cid

    # --- пункт 7: целостность ---
    def test_integrity_check_reports_and_fixes(self):
        cid = self._client("Клиент целостности")
        oid = self._order("Целостность", cid=cid)
        with appmod.app.app_context():
            o = appmod.get_order(oid)
            db = appmod.db()
            db.execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                       (oid, "result", "пропавший.jpg", 10, appmod.now()))
            db.commit()
            extra = appmod.kind_dir(o, "result") / "лишний.jpg"
            extra.write_bytes(b"12345")
            res = appmod.integrity_check(fix=False)
            text = " ".join(res["issues"])
            self.assertIn("пропавший.jpg", text)
            self.assertIn("лишний.jpg", text)
            self.assertFalse(res["ok"])
            res2 = appmod.integrity_check(fix=True)
            fixed = " ".join(res2["fixed"])
            self.assertIn("пропавший.jpg", fixed)
            self.assertIn("лишний.jpg", fixed)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM files WHERE order_id=? AND name='пропавший.jpg'",
                                        (oid,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM files WHERE order_id=? AND name='лишний.jpg'",
                                        (oid,)).fetchone()[0], 1)
            res3 = appmod.integrity_check(fix=False)
            self.assertTrue(res3["ok"], res3["issues"])
        r = self.client.get("/integrity")
        self.assertEqual(r.status_code, 200)
        page = r.get_data(as_text=True)
        self.assertIn("Проверить и исправить", page)
        self.assertIn("Проблем не найдено", page)
        self.assertEqual(self.client.post("/integrity", data={"action": "fix"}).status_code, 302)

    # --- пункт 8: повторные заказы ---
    def test_repeat_reminders_and_snooze(self):
        cid = self._client("Давний клиент")
        old = self._order("Старый заказ", status="Выполнен", cid=cid)
        ago = (datetime.now() - timedelta(days=100)).strftime("%Y-%m-%d %H:%M:%S")
        with appmod.app.app_context():
            appmod.db().execute("UPDATE orders SET completed_at=? WHERE id=?", (ago, old))
            appmod.db().commit()
            rows = appmod.repeat_reminders()
            mine = [r for r in rows if r["order_id"] == old]
            self.assertEqual(len(mine), 1)
            self.assertEqual(mine[0]["days"], 100)
            self.assertEqual(mine[0]["client"], "Давний клиент")
        r = self.client.get("/today")
        self.assertEqual(r.status_code, 200)
        page = r.get_data(as_text=True)
        self.assertIn("Пора напомнить о повторном заказе", page)
        self.assertIn("Давний клиент", page)
        self.assertEqual(self.client.post(f"/repeat/{old}/snooze").status_code, 302)
        with appmod.app.app_context():
            self.assertFalse([r for r in appmod.repeat_reminders() if r["order_id"] == old])
        # новый заказ в работе снимает напоминание
        with appmod.app.app_context():
            appmod.db().execute("DELETE FROM kv WHERE key='repeat_snooze'"); appmod.db().commit()
        fresh = self._order("Новый заказ", status="В работе", cid=cid)
        with appmod.app.app_context():
            self.assertFalse([r for r in appmod.repeat_reminders() if r["order_id"] in (old, fresh)])

    # --- пункт 9: защита данных, самопроверка, проверка обновления на копии ---
    def test_seed_refuses_without_temp_storage(self):
        env = {k: v for k, v in os.environ.items() if k != "STORAGE_ROOT"}
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run([sys.executable, str(ROOT / "tests" / "seed_test_db.py")], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=env, cwd=str(ROOT), timeout=90)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ОТКАЗ", (r.stdout or "") + (r.stderr or ""))
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "orders.db").write_bytes(b"real-looking-db")
            env2 = dict(env); env2["STORAGE_ROOT"] = td
            r2 = subprocess.run([sys.executable, str(ROOT / "tests" / "seed_test_db.py")], capture_output=True,
                                text=True, encoding="utf-8", errors="replace", env=env2, cwd=str(ROOT), timeout=90)
            self.assertNotEqual(r2.returncode, 0)
            self.assertIn("маркера", (r2.stdout or "") + (r2.stderr or ""))
            self.assertEqual((Path(td) / "orders.db").read_bytes(), b"real-looking-db")

    def test_self_check_cli(self):
        with appmod.app.app_context():
            appmod.make_backup("test-selfcheck")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run([sys.executable, str(ROOT / "app.py"), "--self-check"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=env, cwd=str(ROOT), timeout=120)
        out = (r.stdout or "") + (r.stderr or "")
        self.assertIn("OrdersPanel", out)
        self.assertIn("целая", out)
        self.assertEqual(r.returncode, 0, out)

    def test_preflight_update_on_db_copy(self):
        import hashlib
        with tempfile.TemporaryDirectory() as td:
            src = (ROOT / "app.py").read_text(encoding="utf-8")
            src = src.replace('APP_VERSION = "', 'APP_VERSION = "9.99.1" # ', 1)
            f = Path(td) / "app.py"
            f.write_text(src, encoding="utf-8")
            meta = {"version": "9.99.1", "script": "app.py",
                    "script_sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
            with appmod.app.app_context():
                ok, msg = appmod.preflight_update(f, meta)
            self.assertTrue(ok, msg)
            self.assertIn("копии базы", msg)
            bad = Path(td) / "bad.py"
            bad.write_text("это не программа", encoding="utf-8")
            bad_meta = {"version": "9.99.2", "script": "bad.py",
                        "script_sha256": hashlib.sha256(bad.read_bytes()).hexdigest()}
            with appmod.app.app_context():
                ok2, msg2 = appmod.preflight_update(bad, bad_meta)
            self.assertFalse(ok2)
            self.assertIn("не пройдена", msg2)
        # кнопка есть на странице обновления при найденном файле
        r = self.client.get("/update")
        self.assertEqual(r.status_code, 200)

    # --- пункт 10: прогноз ---
    def test_month_forecast_and_workload(self):
        cid = self._client("Клиент прогноза")
        oid = self._order("Заказ на этой неделе", cid=cid,
                          deadline=(date.today() + timedelta(days=2)).isoformat(), amount=5000)
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("INSERT INTO payments(order_id,amount,created,who) VALUES(?,?,?,?)",
                       (oid, 3000, appmod.iso_now(), "тест"))
            db.commit()
            body = orders_reports.build_forecast_html(db, appmod.money, html.escape)
            body2 = orders_reports.build_forecast_html(db, appmod.money, html.escape,
                                                       today=date(2026, 2, 10))
        self.assertIn("Прогноз на", body)
        self.assertIn("Загрузка по неделям", body)
        self.assertIn("февраль 2026", body2)
        self.assertIn("Ожидается за месяц", body2)
        r = self.client.get("/reports")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Прогноз на", r.get_data(as_text=True))
        self.assertIn("Загрузка по неделям", r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
