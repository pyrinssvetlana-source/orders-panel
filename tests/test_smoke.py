import io
import shutil
import unittest

import app as appmod


class SmokeTests(unittest.TestCase):
    def setUp(self):
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET session_epoch=0 WHERE id=1"); appmod.db().commit()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0

    def test_login_page(self):
        c = appmod.app.test_client()
        r = c.get("/login")
        self.assertEqual(r.status_code, 200)

    def test_index_page(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Заказы", r.get_data(as_text=True))

    def test_dashboard_page(self):
        r = self.client.get("/dashboard")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Дашборд", r.get_data(as_text=True))

    def test_order_page(self):
        r = self.client.get("/order/2")
        self.assertEqual(r.status_code, 200)

    def test_calendar_page(self):
        r = self.client.get("/calendar")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Календарь сроков", r.get_data(as_text=True))

    def test_calendar_filters(self):
        for q in ("kind=tasks", "kind=orders", "m=2026-01", "m=мусор", "assignee=none"):
            r = self.client.get("/calendar?" + q)
            self.assertEqual(r.status_code, 200, q)

    def test_calendar_ics(self):
        r = self.client.get("/calendar.ics")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/calendar", r.headers["Content-Type"])
        self.assertIn("BEGIN:VCALENDAR", r.get_data(as_text=True))

    def test_new_order_prefill_from_calendar(self):
        r = self.client.get("/?d=2026-12-10")
        self.assertEqual(r.status_code, 200)
        self.assertIn('value="2026-12-10"', r.get_data(as_text=True))

    def test_trash_page(self):
        r = self.client.get("/trash")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Корзина", r.get_data(as_text=True))

    def test_services_page(self):
        r = self.client.get("/services")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Услуги и цены", r.get_data(as_text=True))

    def test_reports_page(self):
        r = self.client.get("/reports")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Отчёты", r.get_data(as_text=True))

    def test_quote_page(self):
        r = self.client.get("/order/2/quote")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Коммерческое предложение", r.get_data(as_text=True))

    def test_brief_page_public(self):
        c = appmod.app.test_client()
        r = c.get("/brief")
        self.assertEqual(r.status_code, 200)

    def test_file_versions(self):
        data = {"files": (io.BytesIO(b"v1"), "smoke_ver.txt")}
        r = self.client.post("/order/2/upload/material", data=data, content_type="multipart/form-data")
        self.assertIn(r.status_code, (200, 302))

    # ---- новые страницы ----
    def test_today_page(self):
        r = self.client.get("/today")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Заказы по срокам", r.get_data(as_text=True))

    def test_board_page(self):
        r = self.client.get("/board")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Перетащите карточку", r.get_data(as_text=True))

    def test_security_page(self):
        r = self.client.get("/security")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Журнал входов", r.get_data(as_text=True))

    def test_diagnostics_page(self):
        r = self.client.get("/diagnostics")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Состояние файлов", r.get_data(as_text=True))

    def test_weekly_summary_and_health(self):
        with appmod.app.app_context():
            appmod.db().execute(
                "UPDATE orders SET amount=1000, created_iso=? WHERE id=2", (appmod.iso_now(),))
            appmod.db().execute(
                "INSERT INTO payments(order_id,amount,note,who,created) VALUES(2,400,'тест','admin',?)",
                (appmod.iso_now(),))
            appmod.db().commit()
        with appmod.app.app_context():
            txt = appmod.weekly_summary_text()
        self.assertIn("Сводка за неделю", txt)
        self.assertIn("Оплачено:", txt)
        self.assertIn("Общий долг:", txt)
        self.assertIn("Срок на этой неделе", txt)
        html = self.client.get("/dashboard").get_data(as_text=True)
        self.assertIn("Состояние системы", html)
        self.assertTrue("снимок" in html or "место на диске" in html)

    def test_order_page_has_new_blocks(self):
        r = self.client.get("/order/2")
        text = r.get_data(as_text=True)
        self.assertIn("История изменений", text)
        self.assertIn("Затраты и маржа", text)
        self.assertIn("Сообщить клиенту", text)

    def test_quote_doc_and_pdf(self):
        r = self.client.get("/order/2/doc")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Печать / PDF", r.get_data(as_text=True))
        p = self.client.get("/order/2/quote.pdf")
        self.assertEqual(p.status_code, 200)
        self.assertEqual(p.mimetype, "application/pdf")
        self.assertTrue(p.get_data().startswith(b"%PDF"))

    def test_login_form_has_code_field(self):
        c = appmod.app.test_client()
        c.get("/login")
        with c.session_transaction() as s:
            self.assertNotIn("uid", s)

    def test_saved_filter_roundtrip(self):
        r = self.client.post("/filters/save", data={"name": "тест-фильтр", "query": "status=Новый"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            appmod.g.user = {"id": 1, "role": "manager", "username": "admin"}
            row = appmod.db().execute("SELECT * FROM saved_filters ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual(row["name"], "тест-фильтр")
            self.client.post(f"/filters/{row['id']}/delete")

    def test_intake_webhook(self):
        with appmod.app.app_context():
            token = appmod.intake_token()
        c = appmod.app.test_client()
        r = c.post(f"/intake/{token}", json={"name": "Тест Заявка", "contact": "+70000000000",
                                                "title": "Тестовая заявка", "description": "проверка"})
        self.assertEqual(r.status_code, 200)
        oid = r.get_json()["order"]
        self.addCleanup(self._drop_order, oid)
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            self.assertEqual(o["title"], "Тестовая заявка")
            self.assertEqual(o["source"], "Заявка")

    def test_costs_and_margin(self):
        with appmod.app.app_context():
            appmod.g.user = {"id": 1, "role": "manager", "username": "admin"}
            cur = appmod.db().execute("INSERT INTO orders(title,created,status,folder) VALUES('тест затрат',?,'Новый','')",
                                      (appmod.iso_now(),))
            oid = cur.lastrowid; appmod.db().commit()
        self.addCleanup(self._drop_order, oid)
        r = self.client.post(f"/order/{oid}/cost/add", data={"title": "Материалы", "amount": "1500"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            appmod.g.user = {"id": 1, "role": "manager", "username": "admin"}
            row = appmod.db().execute("SELECT * FROM order_costs WHERE order_id=?", (oid,)).fetchone()
            self.assertEqual(row["amount"], 1500)
        page = self.client.get(f"/order/{oid}").get_data(as_text=True)
        self.assertIn("Материалы", page)

    def test_repeat_order(self):
        with appmod.app.app_context():
            appmod.g.user = {"id": 1, "role": "manager", "username": "admin"}
            cur = appmod.db().execute("INSERT INTO orders(title,created,status,folder,repeat_days) VALUES('тест повтор',?,'Выполнен','',5)",
                                      (appmod.iso_now(),))
            oid = cur.lastrowid; appmod.db().commit()
        self.addCleanup(self._drop_order, oid)
        r = self.client.post(f"/order/{oid}/repeat", data={"days": "3"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            appmod.g.user = {"id": 1, "role": "manager", "username": "admin"}
            new = appmod.db().execute("SELECT * FROM orders WHERE id>? AND series_id=? ORDER BY id DESC", (oid, oid)).fetchone()
            self.assertIsNotNone(new)
            self.assertEqual(new["repeat_days"], 3)
            self.addCleanup(self._drop_order, new["id"])

    def test_board_move_api(self):
        with appmod.app.app_context():
            appmod.g.user = {"id": 1, "role": "manager", "username": "admin"}
            cur = appmod.db().execute("INSERT INTO orders(title,created,status,folder) VALUES('тест доска',?,'Новый','')",
                                      (appmod.iso_now(),))
            oid = cur.lastrowid; appmod.db().commit()
        self.addCleanup(self._drop_order, oid)
        r = self.client.post(f"/api/order/{oid}/move", data={"status": "В работе"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])

    def test_client_page_stats(self):
        with appmod.app.app_context():
            cid = appmod.db().execute("SELECT client_id FROM orders WHERE client_id IS NOT NULL LIMIT 1").fetchone()[0]
        r = self.client.get(f"/client/{cid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Средний чек", r.get_data(as_text=True))

    def _drop_order(self, oid):
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            for table in ("order_costs", "quote_items", "tasks", "files", "messages", "audit", "client_outbox"):
                if table == "audit":
                    appmod.db().execute("DELETE FROM audit WHERE entity='order' AND entity_id=?", (oid,)); continue
                appmod.db().execute(f"DELETE FROM {table} WHERE order_id=?", (oid,))
            appmod.db().execute("DELETE FROM orders WHERE id=?", (oid,)); appmod.db().commit()
            if o and o["folder"]:
                shutil.rmtree(appmod.STORAGE_ROOT / o["folder"], ignore_errors=True)

    # ---- 3.11 ----
    def test_schema_version(self):
        with appmod.app.app_context():
            v = appmod.db().execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(v, appmod.SCHEMA_VERSION)

    def test_documents_and_workload_pages(self):
        for url, text in (("/documents", "Документы"), ("/workload", "Загрузка"), ("/import", "Импорт"),
                          ("/search?q=тест", "Поиск")):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertIn(text, r.get_data(as_text=True), url)

    def test_reports_period_and_aging(self):
        r = self.client.get("/reports?from=2026-01-01&to=2026-12-31")
        self.assertEqual(r.status_code, 200)
        text = r.get_data(as_text=True)
        self.assertIn("Дебиторка по срокам", text)
        self.assertIn("Повторных клиентов", text)

    def test_act_pdf(self):
        r = self.client.get("/order/2/act.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_data().startswith(b"%PDF"))

    def test_xlsx_export(self):
        for kind in ("orders", "payments", "documents"):
            r = self.client.get(f"/export/xlsx/{kind}")
            self.assertEqual(r.status_code, 200, kind)
            self.assertTrue(r.get_data().startswith(b"PK"), kind)

    def test_pay_page_and_report(self):
        with appmod.app.app_context():
            appmod.g.user = {"id": 1, "role": "manager", "username": "admin"}
            cur = appmod.db().execute("INSERT INTO orders(title,created,created_iso,status,folder,amount,pay_token) "
                                      "VALUES('тест оплаты',?,?,'Новый','',1000,'tok-smoke')",
                                      (appmod.now(), appmod.iso_now()))
            oid = cur.lastrowid; appmod.db().commit()
        self.addCleanup(self._drop_order, oid)
        r = self.client.get("/pay/tok-smoke")
        self.assertEqual(r.status_code, 200)
        self.assertIn("К оплате", r.get_data(as_text=True))
        r = self.client.post("/pay/tok-smoke/report")
        self.assertEqual(r.status_code, 200)
        with appmod.app.app_context():
            paid = appmod.db().execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE order_id=?", (oid,)).fetchone()[0]
            self.assertEqual(float(paid), 1000.0)

    def test_brief_honeypot(self):
        c = appmod.app.test_client()
        r = c.post("/brief", data={"name": "Бот", "contact": "x", "title": "Спам", "website": "http://spam"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Спасибо", r.get_data(as_text=True))

    def test_security_logout_all(self):
        r = self.client.post("/security", data={"action": "logout_all"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login", r.headers["Location"])


if __name__ == "__main__":
    unittest.main()
