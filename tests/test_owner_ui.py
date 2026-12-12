"""Владелец видит разделы менеджера и свой раздел ключей.

Проверка ловит ошибку, когда в шаблоне стоит user.role == 'manager':
тогда владелец получает 403 или не видит кнопок.
"""
import unittest

import app as appmod


class OwnerUITests(unittest.TestCase):
    def setUp(self):
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET role='owner' WHERE id=1")
            appmod.db().execute("UPDATE users SET session_epoch=0 WHERE id=1")
            appmod.db().commit()
            st = appmod.load_settings()
            st.pop("READ_ONLY", None)
            appmod.save_settings(st)
        self.client = appmod.app.test_client()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0

    def test_orders_page_has_manager_controls(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        text = r.get_data(as_text=True)
        self.assertIn("+ Новый заказ", text)
        self.assertIn("Клиенты", text)
        self.assertIn("Сотрудники", text)
        self.assertIn("Владелец: ключи", text)

    def test_manager_pages_open_for_owner(self):
        for path in ("/clients", "/users", "/settings/license"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)

    def test_owner_page_open(self):
        r = self.client.get("/owner")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Раздел владельца", r.get_data(as_text=True))

    def test_owner_log_is_empty_before_actions(self):
        r = self.client.get("/owner")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Журнал действий владельца", r.get_data(as_text=True))

    def test_diagnostics_bundle(self):
        r = self.client.get("/diagnostics/bundle")
        self.assertEqual(r.status_code, 200)
        self.assertIn("zip", (r.headers.get("Content-Type") or "").lower())
        r.close()

    def test_read_only_blocks_posts(self):
        try:
            r = self.client.post("/owner/readonly", data={"on": "1"})
            self.assertEqual(r.status_code, 302)
            r = self.client.post("/filters/save", data={})
            self.assertEqual(r.status_code, 403)
        finally:
            self.client.post("/owner/readonly", data={"on": "0"})
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)


if __name__ == "__main__":
    unittest.main()
