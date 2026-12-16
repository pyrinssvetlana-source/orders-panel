"""Проверки возможностей 3.25: чек-лист, теги, версии КП, CRM-поля, сводка,
массовая печать, шаблоны документов, отчёты по сотрудникам и воронка."""
import os
import shutil
import unittest
from datetime import date, timedelta

import app as appmod


class FeatureTests(unittest.TestCase):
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
        self.created_orders, self.created_clients = [], []

    def tearDown(self):
        with appmod.app.app_context():
            db = appmod.db()
            for oid in self.created_orders:
                o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
                if o:
                    try: shutil.rmtree(appmod.order_base(o), ignore_errors=True)
                    except Exception: pass
                    for tbl in ("files", "tasks", "payments", "quote_items", "order_costs", "audit",
                                "messages", "client_outbox", "notifications", "order_checklist",
                                "quote_revisions"):
                        try: db.execute(f"DELETE FROM {tbl} WHERE order_id=?", (oid,))
                        except Exception: pass
                    db.execute("DELETE FROM orders WHERE id=?", (oid,))
            for cid in self.created_clients:
                db.execute("DELETE FROM clients WHERE id=?", (cid,))
            db.commit()
        if self._ld is None:
            os.environ.pop("LICENSE_DISABLED", None)
        else:
            os.environ["LICENSE_DISABLED"] = self._ld

    def _order(self, title="Тест 3.25", **kw):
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

    def _client(self, name="Клиент 3.25"):
        with appmod.app.app_context():
            cur = appmod.db().execute("INSERT INTO clients(name,created) VALUES(?,?)", (name, appmod.now()))
            appmod.db().commit()
            cid = cur.lastrowid
        self.created_clients.append(cid)
        return cid

    # ---- чек-лист готовности ----
    def test_checklist_init_toggle_progress_and_warning(self):
        oid = self._order("Чек-лист")
        r = self.client.post(f"/order/{oid}/checklist/init")
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            rows = appmod.checklist_rows(oid)
            self.assertEqual(len(rows), len(appmod.orders_features.CHECKLIST_DEFAULT))
        first = rows[0]["id"]
        r = self.client.post(f"/check/{first}/toggle")
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            done, total = appmod.checklist_progress(appmod.checklist_rows(oid))
        self.assertEqual(done, 1)
        self.assertEqual(total, len(rows))
        # сдача заказа с неотмеченными пунктами предупреждает, но не блокирует
        r = self.client.post(f"/order/{oid}/status", data={"status": "Выполнен"}, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("чек-листа готовности", r.get_data(as_text=True))
        with appmod.app.app_context():
            self.assertEqual(appmod.get_order(oid)["status"], "Выполнен")
        # свой пункт и удаление
        r = self.client.post(f"/order/{oid}/checklist/add", data={"title": "Свой пункт"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            titles = [x["title"] for x in appmod.checklist_rows(oid)]
        self.assertIn("Свой пункт", titles)
        html = self.client.get(f"/order/{oid}").get_data(as_text=True)
        self.assertIn("Чек-лист готовности", html)

    # ---- теги ----
    def test_tags_edit_and_filter(self):
        oid = self._order("Теговый заказ", tags="")
        r = self.client.post(f"/order/{oid}/edit", data={
            "title": "Теговый заказ", "status": "Новый", "assignee": "", "client_id": "",
            "source": "", "repeat_days": "0", "tags": "#Срочно, визитки, срочно"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            tags = appmod.get_order(oid)["tags"]
        self.assertEqual(tags, "срочно,визитки")
        self.assertEqual(appmod.orders_features.parse_tags("a, b , A; c"), "a,b,c")
        html = self.client.get("/?tag=визитки").get_data(as_text=True)
        self.assertIn("Теговый заказ", html)
        html2 = self.client.get("/?tag=нетакого").get_data(as_text=True)
        self.assertNotIn("Теговый заказ", html2)

    # ---- версии КП ----
    def test_quote_revisions_save_compare_and_auto(self):
        oid = self._order("Версии КП", quote_discount=0)
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)", (oid, "Дизайн", 1, 5000))
            db.commit()
        r = self.client.post(f"/order/{oid}/quote/revision", data={"note": "первая"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            rev = appmod.db().execute("SELECT * FROM quote_revisions WHERE order_id=? ORDER BY id DESC", (oid,)).fetchone()
            self.assertEqual(rev["total"], 5000)
            rid = rev["id"]
            db = appmod.db()
            db.execute("UPDATE quote_items SET qty=2 WHERE order_id=?", (oid,))
            db.execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)", (oid, "Печать", 1, 1000))
            db.commit()
        html = self.client.get(f"/order/{oid}/quote/revision/{rid}").get_data(as_text=True)
        self.assertIn("изменено", html)
        self.assertIn("добавлено", html)
        self.assertIn("Печать", html)
        # автоматический снимок при переводе в «Отправлено»
        r = self.client.post(f"/order/{oid}/quote/settings", data={"kind": "КП", "discount": "0", "status": "Отправлено"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            revs = appmod.db().execute("SELECT * FROM quote_revisions WHERE order_id=? ORDER BY id DESC", (oid,)).fetchall()
        self.assertGreaterEqual(len(revs), 2)
        self.assertIn("Отправлено", revs[0]["note"])
        page = self.client.get(f"/order/{oid}/quote").get_data(as_text=True)
        self.assertIn("Версии КП", page)
        self.assertIn("Сравнить с текущим", page)

    # ---- CRM-карточка клиента ----
    def test_client_crm_fields_and_followup(self):
        cid = self._client("CRM клиент")
        r = self.client.post(f"/client/{cid}/edit", data={
            "name": "CRM клиент", "phone": "+79990000000", "email": "", "notes": "", "regular": "",
            "telegram": "", "whatsapp": "", "address": "Москва, ул. Тестовая, 1",
            "birthday": "1990-05-01", "next_contact": "2020-01-01"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            c = appmod.db().execute("SELECT * FROM clients WHERE id=?", (cid,)).fetchone()
        self.assertEqual(c["address"], "Москва, ул. Тестовая, 1")
        self.assertEqual(c["birthday"], "1990-05-01")
        self.assertEqual(c["next_contact"], "2020-01-01")
        html = self.client.get(f"/client/{cid}").get_data(as_text=True)
        self.assertIn("Пора связаться с клиентом", html)
        self.assertIn("Москва, ул. Тестовая, 1", html)
        today = self.client.get("/today").get_data(as_text=True)
        self.assertIn("Пора связаться с клиентами", today)
        self.assertIn("CRM клиент", today)

    # ---- сводка ----
    def test_digest_text_and_send_route(self):
        oid = self._order("Просроченный для сводки", deadline=(date.today() - timedelta(days=2)).isoformat())
        with appmod.app.app_context():
            text = appmod.digest_text()
        self.assertIn("Сводка панели заказов", text)
        self.assertIn("Просрочено заказов", text)
        self.assertIn("Просроченный для сводки", text)
        r = self.client.post("/notifications/digest/send", follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("сводк", r.get_data(as_text=True).lower())
        page = self.client.get("/notifications").get_data(as_text=True)
        self.assertIn("Отправить сводку", page)

    # ---- массовая печать ----
    def test_bulk_print(self):
        o1 = self._order("Печать 1")
        o2 = self._order("Печать 2")
        r = self.client.get(f"/orders/print?ids={o1},{o2}")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("Печать заказов (2)", html)
        self.assertIn("Печать 1", html)
        self.assertIn("Печать 2", html)
        self.assertIn("window.print()", html)
        r = self.client.get("/orders/print?ids=")
        self.assertEqual(r.status_code, 302)

    # ---- шаблоны документов ----
    def test_doc_templates_render_and_custom(self):
        oid = self._order("Договор-тест", amount=12000)
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)", (oid, "Дизайн", 2, 6000))
            db.commit()
        for kind, word in (("contract", "ДОГОВОР"), ("act", "АКТ ВЫПОЛНЕННЫХ"), ("invoice", "СЧЁТ НА ОПЛАТУ")):
            r = self.client.get(f"/order/{oid}/doc/{kind}")
            self.assertEqual(r.status_code, 200)
            html = r.get_data(as_text=True)
            self.assertIn(word, html)
            self.assertIn("Договор-тест", html)
        r = self.client.get(f"/order/{oid}/doc/unknown")
        self.assertEqual(r.status_code, 404)
        # свой шаблон из настроек
        st = appmod.load_settings()
        st["DOC_TPL_CONTRACT"] = "МОЙ ДОГОВОР {number} для {client} на {amount}"
        appmod.save_settings(st)
        try:
            html = self.client.get(f"/order/{oid}/doc/contract").get_data(as_text=True)
            self.assertIn("МОЙ ДОГОВОР", html)
            self.assertIn("12", html)
        finally:
            st = appmod.load_settings(); st.pop("DOC_TPL_CONTRACT", None); appmod.save_settings(st)

    # ---- отчёты: графики, воронка, сотрудники ----
    def test_reports_staff_and_funnel(self):
        self._order("Отчётный заказ")
        html = self.client.get("/reports").get_data(as_text=True)
        self.assertIn("Воронка заказов", html)
        self.assertIn("Отчёт по сотрудникам", html)
        self.assertIn("Динамика", html)
        self.assertIn("Нагрузка", html)

    # ---- календарь: блок ближайших сроков ----
    def test_calendar_agenda(self):
        self._order("Скорый срок", deadline=(date.today() + timedelta(days=1)).isoformat())
        html = self.client.get("/calendar").get_data(as_text=True)
        self.assertIn("Просрочено и на 7 дней вперёд", html)
        self.assertIn("Скорый срок", html)


if __name__ == "__main__":
    unittest.main()
