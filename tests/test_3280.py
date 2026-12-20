"""Релиз 3.28.0: постоянный адрес туннеля, диагностика связи, офлайн-кэш страниц,
откат изменений заказа, быстрые действия на телефоне, скачивание снимков."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app as appmod


class Release3280Tests(unittest.TestCase):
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

    def tearDown(self):
        if self._ld is None:
            os.environ.pop("LICENSE_DISABLED", None)
        else:
            os.environ["LICENSE_DISABLED"] = self._ld

    def _order(self):
        with appmod.app.app_context():
            db = appmod.db()
            now = appmod.iso_now()
            cur = db.execute(
                "INSERT INTO orders(title,client,description,deadline,status,folder,created,created_iso,updated_at,assignee_id,amount) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("Заказ 3.28", "", "", "", "Новый", "", appmod.now(), now, now, 1, 1000))
            db.commit()
            return cur.lastrowid

    def test_service_worker_serves_cached_page_offline(self):
        js = self.client.get("/sw.js").get_data(as_text=True)
        self.assertIn("orders-v5", js)
        self.assertIn("caches.match(r)", js)
        self.assertIn("caches.match('/offline')", js)

    def test_order_status_rollback(self):
        oid = self._order()
        r = self.client.post(f"/order/{oid}/status", data={"status": "В работе"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()
            self.assertEqual(o["status"], "В работе")
            a = appmod.db().execute(
                "SELECT id FROM audit WHERE entity='order' AND entity_id=? AND action='status' ORDER BY id DESC LIMIT 1",
                (oid,)).fetchone()
        r = self.client.post(f"/order/{oid}/rollback/{a['id']}")
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()
            self.assertEqual(o["status"], "Новый")

    def test_order_page_has_mobile_quick_actions_and_rollback(self):
        oid = self._order()
        self.client.post(f"/order/{oid}/status", data={"status": "В работе"})
        html = self.client.get(f"/order/{oid}").get_data(as_text=True)
        self.assertIn("mquick", html)
        self.assertIn("💬 Клиенту", html)
        self.assertIn("🗨 Общение", html)
        self.assertNotIn("→ Новый", html)
        self.assertIn("↩ Вернуть", html)

    def test_clients_photo_uses_camera(self):
        html = self.client.get("/clients").get_data(as_text=True)
        self.assertIn('name="photo" accept="image/*" capture="environment"', html)

    def test_backup_download(self):
        with appmod.app.app_context():
            p = appmod.make_backup("test")
        self.assertIsNotNone(p)
        r = self.client.get(f"/backups/download/{p.name}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(r.mimetype, ("application/zip", "application/x-zip-compressed"))
        r.close()
        self.assertEqual(self.client.get("/backups/download/..%2Forders.db").status_code, 404)

    def test_api_notif_returns_link(self):
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("DELETE FROM notifications WHERE user_id=1")
            db.execute("INSERT INTO notifications(user_id,kind,entity,entity_id,title,body,link,created,read) "
                       "VALUES(1,'test','order',1,'Новое сообщение','','/order/1',?,0)", (appmod.iso_now(),))
            db.commit()
        j = self.client.get("/api/notif").get_json()
        self.assertEqual(j.get("link"), "/order/1")
        self.assertEqual(j.get("title"), "Новое сообщение")

    def test_tunnel_named_cfg_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "tunnel_named.json"
            with patch.object(appmod, "TUNNEL_NAMED_FILE", f):
                appmod.tunnel_named_save("tok123", "https://Orders.Example.ru/")
                cfg = appmod.tunnel_named_cfg()
                self.assertEqual(cfg, {"token": "tok123", "host": "orders.example.ru"})
                appmod.tunnel_named_save("", "")
                self.assertEqual(appmod.tunnel_named_cfg(), {"token": "", "host": ""})

    def test_named_tunnel_launch_uses_token(self):
        class FakeProc:
            def __init__(self):
                self.stdout = iter(())
                self.args = None
            def poll(self): return 0
            def terminate(self): pass
            def wait(self, timeout=None): return 0

        proc = FakeProc()
        with patch.object(appmod, "tunnel_named_cfg", return_value={"token": "abc:def", "host": "orders.example.ru"}), \
             patch.object(appmod, "cloudflared_exe", return_value=Path("cloudflared.exe")), \
             patch.object(appmod, "_kill_orphan_cloudflared"), \
             patch.object(appmod, "tunnel_last_ok_write"), \
             patch.object(appmod, "tunnel_file_write"), \
             patch.object(appmod.subprocess, "Popen", return_value=proc) as popen, \
             patch.object(appmod, "_TUNNEL", {"proc": None, "url": "", "error": "", "kind": "", "want": False,
                                              "downloading": False, "watch": False}), \
             patch.object(appmod, "_TUNNEL_LOCK", __import__("threading").Lock()):
            ok = appmod._tunnel_launch()
            self.assertTrue(ok)
            cmd = popen.call_args[0][0]
            self.assertIn("run", cmd)
            self.assertIn("--token", cmd)
            self.assertIn("abc:def", cmd)

    def test_diag_page_renders_results(self):
        diag = [{"name": "Интернет", "ok": True, "text": "Соединение с интернетом есть"},
                {"name": "Туннель", "ok": False, "text": "Выключен"}]
        net = {"lan": False, "port": 5000, "addrs": [], "win": False, "env": False, "local": True}
        with patch.object(appmod, "tunnel_diag", return_value=diag), \
             patch.object(appmod, "tunnel_status", return_value={"on": False, "url": "", "source": "", "note": "", "busy": False}), \
             patch.object(appmod, "network_info", return_value=net):
            r = self.client.post("/settings/phone/diag")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("Проверить соединение", html)
        self.assertIn("Соединение с интернетом есть", html)
        self.assertIn("Постоянный адрес", html)


if __name__ == "__main__":
    unittest.main()
