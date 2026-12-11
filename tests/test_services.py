"""Каталог услуг: добавление, правка, удаление."""
import unittest

import app as appmod


class ServiceTests(unittest.TestCase):
    def setUp(self):
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET session_epoch=0 WHERE id=1")
            appmod.db().commit()

    def _add(self, name="Тестовая услуга", price="100", unit="шт"):
        self.client.post("/services", data={"name": name, "price": price, "unit": unit})
        with appmod.app.app_context():
            return appmod.db().execute("SELECT * FROM services WHERE name=?", (name,)).fetchone()

    def _row(self, sid):
        with appmod.app.app_context():
            return appmod.db().execute("SELECT * FROM services WHERE id=?", (sid,)).fetchone()

    def tearDown(self):
        with appmod.app.app_context():
            appmod.db().execute("DELETE FROM services WHERE name LIKE 'Тестовая услуга%'")
            appmod.db().commit()

    def test_edit_service(self):
        s = self._add()
        self.assertIsNotNone(s)
        r = self.client.post(f"/service/{s['id']}/edit",
                             data={"name": "Тестовая услуга 2", "price": "2500,50", "unit": "час"})
        self.assertEqual(r.status_code, 302)
        row = self._row(s["id"])
        self.assertEqual(row["name"], "Тестовая услуга 2")
        self.assertEqual(float(row["price"]), 2500.5)
        self.assertEqual(row["unit"], "час")

    def test_page_shows_fields(self):
        s = self._add(price="777")
        html = self.client.get("/services").get_data(as_text=True)
        self.assertIn('name=\'price\' value="777"', html)
        self.assertIn(f"/service/{s['id']}/edit", html)

    def test_empty_name_rejected(self):
        s = self._add()
        r = self.client.post(f"/service/{s['id']}/edit", data={"name": "  ", "price": "5", "unit": "шт"})
        self.assertEqual(r.status_code, 302)
        row = self._row(s["id"])
        self.assertEqual(row["name"], "Тестовая услуга")
        self.assertEqual(float(row["price"]), 100.0)

    def test_delete_service(self):
        s = self._add()
        r = self.client.post(f"/service/{s['id']}/delete")
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(self._row(s["id"]))


if __name__ == "__main__":
    unittest.main()
