"""Проверки страницы заказа: карточка-сводка, быстрое изменение и окно редактирования,
компактные пустые разделы файлов."""
import os
import shutil
import unittest

import app as appmod


class OrderUITests(unittest.TestCase):
    def setUp(self):
        self._ld = os.environ.get("LICENSE_DISABLED")
        os.environ["LICENSE_DISABLED"] = "1"
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("UPDATE users SET session_epoch=0, role='manager' WHERE id=1")
            db.commit()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0
        self.oid = self._order()

    def tearDown(self):
        with appmod.app.app_context():
            db = appmod.db()
            o = db.execute("SELECT * FROM orders WHERE id=?", (self.oid,)).fetchone()
            if o:
                try: shutil.rmtree(appmod.order_base(o), ignore_errors=True)
                except Exception: pass
                for tbl in ("files", "tasks", "payments", "order_costs", "audit", "messages",
                            "client_outbox", "notifications", "order_checklist"):
                    try: db.execute(f"DELETE FROM {tbl} WHERE order_id=?", (self.oid,))
                    except Exception: pass
                db.execute("DELETE FROM orders WHERE id=?", (self.oid,))
            db.execute("UPDATE users SET role='manager' WHERE id=1")
            db.commit()
        if self._ld is None:
            os.environ.pop("LICENSE_DISABLED", None)
        else:
            os.environ["LICENSE_DISABLED"] = self._ld

    def _order(self, **kw):
        with appmod.app.app_context():
            now = appmod.iso_now()
            fields = {"title": "Заказ-сводка", "status": "Новый", "folder": "", "created": appmod.now(),
                      "created_iso": now, "updated_at": now, "assignee_id": 1}
            fields.update(kw)
            cur = appmod.db().execute(
                f"INSERT INTO orders({', '.join(fields)}) VALUES({', '.join('?' for _ in fields)})",
                list(fields.values()))
            appmod.db().commit()
            return cur.lastrowid

    def test_summary_card_and_quick_controls(self):
        html = self.client.get(f"/order/{self.oid}").get_data(as_text=True)
        self.assertIn('id="order-summary"', html)
        self.assertIn(f"Заказ №{self.oid}: Заказ-сводка", html)
        self.assertIn(f'action="/order/{self.oid}/quick"', html)
        self.assertIn('name="field" value="status"', html)
        self.assertIn('name="field" value="assignee"', html)
        self.assertIn('name="field" value="deadline"', html)
        self.assertIn('id="editOrderBtn"', html)
        self.assertIn('id="editorder"', html)
        self.assertIn('id="editorderform"', html)

    def test_edit_form_moved_into_dialog(self):
        html = self.client.get(f"/order/{self.oid}").get_data(as_text=True)
        self.assertNotIn(f'<form class="box" method="post" action="/order/{self.oid}/edit"', html)
        dialog_start = html.index('id="editorder"')
        form_start = html.index('id="editorderform"')
        self.assertGreater(form_start, dialog_start)
        self.assertIn('name="repeat_days"', html)

    def test_quick_update_fields(self):
        r = self.client.post(f"/order/{self.oid}/quick", data={"field": "status", "value": "В работе"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (self.oid,)).fetchone()
            self.assertEqual(o["status"], "В работе")
        r = self.client.post(f"/order/{self.oid}/quick", data={"field": "assignee", "value": ""})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (self.oid,)).fetchone()
            self.assertIsNone(o["assignee_id"])
        r = self.client.post(f"/order/{self.oid}/quick", data={"field": "deadline", "value": "2026-12-31"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            db = appmod.db()
            o = db.execute("SELECT * FROM orders WHERE id=?", (self.oid,)).fetchone()
            self.assertEqual(o["deadline"], "2026-12-31")
            rows = db.execute("SELECT note FROM audit WHERE entity='order' AND entity_id=?", (self.oid,)).fetchall()
            notes = {r["note"] for r in rows}
            self.assertIn("срок", notes)
            self.assertIn("исполнитель", notes)
        # неверный статус отклоняется
        r = self.client.post(f"/order/{self.oid}/quick", data={"field": "status", "value": "Неизвестный"})
        self.assertEqual(r.status_code, 403)

    def test_executor_can_change_status_but_not_assignee(self):
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET role='executor' WHERE id=1")
            appmod.db().commit()
        try:
            html = self.client.get(f"/order/{self.oid}").get_data(as_text=True)
            self.assertIn("<option selected disabled>Новый</option>", html)
            r = self.client.post(f"/order/{self.oid}/quick", data={"field": "assignee", "value": ""})
            self.assertEqual(r.status_code, 403)
            r = self.client.post(f"/order/{self.oid}/quick", data={"field": "status", "value": "В работе"})
            self.assertEqual(r.status_code, 302)
        finally:
            with appmod.app.app_context():
                appmod.db().execute("UPDATE users SET role='manager' WHERE id=1")
                appmod.db().commit()

    def test_empty_file_sections_are_compact(self):
        html = self.client.get(f"/order/{self.oid}").get_data(as_text=True)
        self.assertIn('class="box fsec collapsible is-empty" id="sec-material"', html)
        self.assertIn('class="box fsec collapsible is-empty" id="sec-result"', html)
        self.assertIn('class="box fsec collapsible is-empty" id="sec-portfolio"', html)
        self.assertIn("Перетащите файлы сюда или нажмите, чтобы выбрать", html)
        self.assertNotIn('class="fmode"', html)
        self.assertIn('href="/static/app.css?v=', html)
        css = self.client.get("/static/app.css").get_data(as_text=True)
        self.assertIn(".fsec.is-empty", css)


if __name__ == "__main__":
    unittest.main()
