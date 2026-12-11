"""Страница КП: общее оформление панели и позиции."""
import unittest

import app as appmod


class QuotePageTests(unittest.TestCase):
    def setUp(self):
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0
        with appmod.app.app_context():
            self.oid = appmod.db().execute("SELECT id FROM orders ORDER BY id LIMIT 1").fetchone()["id"]

    def test_page_uses_common_layout(self):
        html = self.client.get(f"/order/{self.oid}/quote").get_data(as_text=True)
        for marker in ("class='box'", "class='grid one'", "Позиции", "Настройки документа", "Скачать PDF"):
            self.assertIn(marker, html)
        self.assertIn("Панель заказов", html)

    def test_empty_quote_shows_hint(self):
        with appmod.app.app_context():
            appmod.db().execute("DELETE FROM quote_items WHERE order_id=?", (self.oid,))
            appmod.db().commit()
        html = self.client.get(f"/order/{self.oid}/quote").get_data(as_text=True)
        self.assertIn("Позиций пока нет", html)


if __name__ == "__main__":
    unittest.main()
