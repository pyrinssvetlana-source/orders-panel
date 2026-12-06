import io
import unittest

import app as appmod


class SmokeTests(unittest.TestCase):
    def setUp(self):
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with self.client.session_transaction() as s:
            s["uid"] = 1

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


if __name__ == "__main__":
    unittest.main()
