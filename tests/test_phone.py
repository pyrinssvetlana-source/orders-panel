"""Страница «Приложение на телефон»: QR-коды, HTTPS-туннель, установка PWA."""
import unittest
from unittest.mock import patch

import app as appmod


class PhonePageTests(unittest.TestCase):
    def setUp(self):
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET session_epoch=0, role='manager' WHERE id=1")
            appmod.db().commit()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0
        self.off = {"on": False, "url": "", "source": "", "note": ""}
        self.on = {"on": True, "url": "https://demo.app.lhr.life", "source": "program", "note": ""}
        self.net_off = {"lan": False, "port": 5000, "addrs": [], "win": False, "env": False, "local": True}
        self._old = (appmod.RUN_HOST, appmod.RUN_PORT)

    def tearDown(self):
        appmod.RUN_HOST, appmod.RUN_PORT = self._old

    def _get_phone(self, tun=None, net=None):
        with patch.object(appmod, "tunnel_status", return_value=tun or self.off), \
             patch.object(appmod, "network_info", return_value=net or self.net_off):
            return self.client.get("/settings/phone")

    def test_page_shows_install_help(self):
        r = self._get_phone()
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("Приложение на телефон", html)
        self.assertIn("Как установить", html)
        self.assertIn("Android", html)
        self.assertIn("iPhone", html)
        self.assertIn("Включить доступ из интернета (HTTPS)", html)

    def test_tunnel_on_shows_url_qr_and_stop(self):
        r = self._get_phone(tun=self.on)
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("https://demo.app.lhr.life", html)
        self.assertIn("Выключить HTTPS-туннель", html)
        self.assertIn("qr.png", html)

    def test_tunnel_stop_action(self):
        with patch.object(appmod, "tunnel_stop") as stop:
            r = self.client.post("/settings/phone/tunnel", data={"action": "stop"})
        self.assertEqual(r.status_code, 302)
        stop.assert_called_once()

    def test_tunnel_start_only_from_computer_window(self):
        with patch.object(appmod, "tunnel_start", return_value=(True, "ок")) as start:
            r = self.client.post("/settings/phone/tunnel", data={"action": "start"},
                                 headers={"Host": "demo.app.lhr.life"})
        self.assertEqual(r.status_code, 302)
        start.assert_not_called()

    def test_qr_for_known_address_only(self):
        net = {"lan": True, "port": 5000, "addrs": [{"url": "http://192.168.1.50:5000", "note": ""}],
               "win": False, "env": False, "local": True}
        with patch.object(appmod, "tunnel_status", return_value=self.off), \
             patch.object(appmod, "network_info", return_value=net):
            r = self.client.get("/settings/phone/qr.png?u=http://192.168.1.50:5000")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.mimetype, "image/png")
            r = self.client.get("/settings/phone/qr.png?u=https://evil.example")
            self.assertEqual(r.status_code, 404)

    def test_status_busy_while_starting(self):
        with patch.dict(appmod._TUNNEL, {"proc": None, "url": "", "want": True, "dead": 0,
                                           "error": "", "downloading": False, "kind": ""}):
            st = appmod.tunnel_status()
        self.assertFalse(st["on"])
        self.assertTrue(st["busy"])
        self.assertTrue(st["note"])

    def test_service_worker_retries_navigation(self):
        r = self.client.get("/sw.js")
        self.assertEqual(r.status_code, 200)
        js = r.get_data(as_text=True)
        self.assertIn("orders-v7", js)
        self.assertIn("retry(r,1200)", js)
        self.assertIn("caches.match('/offline')", js)

    def test_offline_page_auto_reloads(self):
        r = self.client.get("/offline")
        self.assertEqual(r.status_code, 200)
        self.assertIn("location.replace('/')", r.get_data(as_text=True))

    def test_manifest_has_app_fields(self):
        r = self.client.get("/manifest.webmanifest")
        self.assertEqual(r.status_code, 200)
        m = r.get_json()
        self.assertEqual(m.get("display"), "standalone")
        self.assertEqual(m.get("scope"), "/")
        self.assertEqual(m.get("lang"), "ru")
        self.assertTrue(m.get("shortcuts"))


if __name__ == "__main__":
    unittest.main()
