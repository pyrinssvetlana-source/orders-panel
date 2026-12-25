"""3.31: личный кабинет клиента — программа для телефона и компьютера.

Проверяет просмотр заказов, оплату, сообщения и работу с готовыми работами.
"""
import io
import os
import shutil
import unittest
from datetime import date, timedelta

import app as appmod


class ClientCabinetTests(unittest.TestCase):
    def setUp(self):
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
                for t in ("files", "file_versions", "quote_items", "payments", "online_payments", "audit",
                          "share_access", "annotations", "messages", "tasks", "client_outbox"):
                    try: db.execute(f"DELETE FROM {t} WHERE order_id=?", (oid,))
                    except Exception: pass
                db.execute("DELETE FROM orders WHERE id=?", (oid,))
            for cid in self.clients:
                db.execute("DELETE FROM share_access WHERE token IN (SELECT portal_token FROM clients WHERE id=?)", (cid,))
                db.execute("DELETE FROM clients WHERE id=?", (cid,))
            db.execute("DELETE FROM rate_events")
            db.commit()

    def _order(self, title="Заказ", **kw):
        with appmod.app.app_context():
            now = appmod.iso_now()
            f = {"title": title, "status": "Новый", "folder": "", "created": appmod.now(),
                 "created_iso": now, "updated_at": now}
            f.update(kw)
            cur = appmod.db().execute(f"INSERT INTO orders({', '.join(f)}) VALUES({', '.join('?' for _ in f)})",
                                      list(f.values()))
            appmod.db().commit()
            oid = cur.lastrowid
            appmod.init_order_folder(oid, title)
        self.orders.append(oid)
        return oid

    def _client(self, name="Клиент"):
        with appmod.app.app_context():
            cid = appmod.db().execute("INSERT INTO clients(name,created) VALUES(?,?)",
                                      (name, appmod.now())).lastrowid
            appmod.db().commit()
        self.clients.append(cid)
        return cid

    def _portal(self, cid):
        with appmod.app.app_context():
            return appmod.ensure_portal_token(cid)

    def _file(self, oid, kind, name, data=b"test-data"):
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            p = appmod.kind_dir(o, kind) / name
            p.write_bytes(data)
            fid = appmod.db().execute(
                "INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                (oid, kind, name, p.stat().st_size, appmod.now())).lastrowid
            appmod.db().commit()
        return fid

    def _payment(self, oid, amount, note="наличные"):
        with appmod.app.app_context():
            appmod.db().execute("INSERT INTO payments(order_id,amount,note,who,created) VALUES(?,?,?,?,?)",
                                (oid, amount, note, "Тест", appmod.now()))
            appmod.db().commit()

    # --- просмотр ---
    def test_cabinet_home_and_order_page(self):
        cid = self._client("ООО Ромашка")
        portal = self._portal(cid)
        oid = self._order("Логотип", client_id=cid, client="ООО Ромашка", amount=5000,
                          description="Сделать логотип и визитку", deadline="2027-01-15")
        self._payment(oid, 2000)
        with appmod.app.app_context():
            for nm, qty, price in (("Дизайн логотипа", 1, 4000), ("Визитка", 2, 500)):
                appmod.db().execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)",
                                    (oid, nm, qty, price))
            appmod.db().commit()
        self._file(oid, "result", "логотип.png", b"\x89PNG\r\n\x1a\n")

        r = self.client.get(f"/c/{portal}")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("ООО Ромашка", html)
        self.assertIn("Логотип", html)
        self.assertIn(f"/c/{portal}/order/{oid}", html)
        self.assertIn("Оплатить", html)
        self.assertIn("Готовые работы: 1", html)
        self.assertIn("5 000,00", html)

        r = self.client.get(f"/c/{portal}/order/{oid}")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("Сделать логотип и визитку", html)
        self.assertIn("логотип.png", html)
        self.assertIn("Дизайн логотипа", html)
        self.assertIn("Визитка", html)
        self.assertIn("2 000,00", html)
        self.assertIn("3 000,00", html)
        self.assertIn("Одобрить", html)
        self.assertIn("Обсуждение", html)

        with appmod.app.app_context():
            acts = [r["action"] for r in appmod.db().execute(
                "SELECT action FROM share_access WHERE token=? ORDER BY id", (portal,)).fetchall()]
        self.assertIn("portal_open", acts)

    def test_cabinet_manifest(self):
        cid = self._client("Клиент манифеста")
        portal = self._portal(cid)
        r = self.client.get(f"/c/{portal}/manifest.webmanifest")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertEqual(data["display"], "standalone")
        self.assertIn(f"/c/{portal}", data["start_url"])
        self.assertEqual(data["id"], data["start_url"])
        self.assertEqual(data["scope"], data["start_url"])
        self.assertTrue(data["name"] == "Личный кабинет" or data["name"].endswith(" — Личный кабинет"))
        self.assertTrue(data["short_name"])
        self.assertEqual(data["display_override"], ["standalone"])
        self.assertTrue(data["description"])
        self.assertEqual(self.client.get("/c/нет-такого/manifest.webmanifest").status_code, 404)
        # служебный скрипт и кнопка установки на телефон
        r = self.client.get(f"/c/{portal}/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("javascript", r.mimetype)
        self.assertEqual(r.headers.get("Service-Worker-Allowed"), f"/c/{portal}")
        self.assertIn("fetch", r.get_data(as_text=True))
        self.assertIn("Нет связи", r.get_data(as_text=True))
        self.assertEqual(self.client.get("/c/нет-такого/sw.js").status_code, 404)
        html = self.client.get(f"/c/{portal}").get_data(as_text=True)
        self.assertIn("Установить на телефон", html)
        self.assertIn("beforeinstallprompt", html)
        self.assertIn("serviceWorker", html)
        self.assertIn(f"/c/{portal}/sw.js", html)
        self.assertIn("manifest.webmanifest", html)
        # страница заказа тоже подключает служебный скрипт
        cid2 = self._client("Клиент SW")
        portal2 = self._portal(cid2)
        oid = self._order("Заказ SW", client_id=cid2, client="Клиент SW", amount=100)
        html = self.client.get(f"/c/{portal2}/order/{oid}").get_data(as_text=True)
        self.assertIn(f"/c/{portal2}/sw.js", html)
        self.assertIn("manifest.webmanifest", html)
        self.assertIn("apple-touch-icon", html)

    # --- безопасность ---
    def test_cabinet_other_client_order_is_closed(self):
        a = self._client("Клиент А"); b = self._client("Клиент Б")
        pa, pb = self._portal(a), self._portal(b)
        oa = self._order("Заказ А", client_id=a, client="Клиент А", amount=100)
        ob = self._order("Заказ Б", client_id=b, client="Клиент Б", amount=100)
        archived = self._order("Архивный", client_id=a, client="Клиент А", amount=100)
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (archived,)).fetchone()
            appmod.db().execute("UPDATE orders SET archived=1, archive_root=?, archive_folder=? WHERE id=?",
                                (str(appmod.STORAGE_ROOT), o["folder"], archived)); appmod.db().commit()
        self.assertEqual(self.client.get(f"/c/{pa}/order/{oa}").status_code, 200)
        self.assertEqual(self.client.get(f"/c/{pa}/order/{ob}").status_code, 404)
        self.assertEqual(self.client.get(f"/c/{pb}/order/{oa}").status_code, 404)
        self.assertEqual(self.client.get(f"/c/{pa}/order/{archived}").status_code, 404)
        self.assertEqual(self.client.post(f"/c/{pa}/order/{ob}/message", data={"text": "чужое"}).status_code, 404)
        self.assertEqual(self.client.get(f"/c/{pa}/order/{ob}/pay").status_code, 404)
        # ссылка с кодом заказа без верного токена не работает
        self.assertEqual(self.client.get(f"/c/неверный/order/{oa}").status_code, 404)

    def test_cabinet_expired_link_blocks_actions(self):
        cid = self._client("Клиент срока")
        portal = self._portal(cid)
        oid = self._order("Заказ срока", client_id=cid, client="Клиент срока", amount=100)
        old = (date.today() - timedelta(days=400)).strftime("%Y-%m-%d %H:%M:%S")
        with appmod.app.app_context():
            appmod.db().execute("UPDATE clients SET portal_token_at=? WHERE id=?", (old, cid)); appmod.db().commit()
        r = self.client.get(f"/c/{portal}/order/{oid}")
        self.assertIn("Ссылка устарела", r.get_data(as_text=True))
        r = self.client.post(f"/c/{portal}/order/{oid}/message", data={"text": "не должно пройти"})
        self.assertIn("Ссылка устарела", r.get_data(as_text=True))
        with appmod.app.app_context():
            n = appmod.db().execute("SELECT COUNT(*) FROM messages WHERE order_id=?", (oid,)).fetchone()[0]
        self.assertEqual(n, 0)

    def test_cabinet_hides_internal_files(self):
        cid = self._client("Клиент файлов")
        portal = self._portal(cid)
        oid = self._order("Заказ файлов", client_id=cid, client="Клиент файлов")
        res = self._file(oid, "result", "готово.png", b"\x89PNG\r\n\x1a\n")
        mat = self._file(oid, "material", "материалы.txt", b"txt")
        src = self._file(oid, "source", "секрет.txt", b"secret")
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("готово.png", html)
        self.assertNotIn("материалы.txt", html)
        self.assertNotIn("секрет.txt", html)
        self.assertEqual(self.client.get(f"/c/{portal}/order/{oid}/f/{res}").status_code, 200)
        for x in (mat, src):
            self.assertEqual(self.client.get(f"/c/{portal}/order/{oid}/f/{x}").status_code, 404)
            self.assertEqual(self.client.get(f"/c/{portal}/order/{oid}/f/{x}/raw").status_code, 404)
            self.assertEqual(self.client.post(f"/c/{portal}/order/{oid}/file/{x}/approve").status_code, 404)
            self.assertEqual(self.client.post(f"/c/{portal}/order/{oid}/file/{x}/reject").status_code, 404)
            self.assertEqual(self.client.post(f"/c/{portal}/order/{oid}/annotate/{x}", data={"text": "x"}).status_code, 404)

    def test_share_link_shows_only_ready_works(self):
        oid = self._order("Заказ ссылки ", client="Клиент ссылки")
        with appmod.app.app_context():
            tok = appmod.ensure_share_token(oid)
        res = self._file(oid, "result", "готово.png", b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        mat = self._file(oid, "material", "материалы.txt", b"mat")
        src = self._file(oid, "source", "исходник.txt", b"src")
        html = self.client.get(f"/s/{tok}").get_data(as_text=True)
        self.assertIn("готово.png", html)
        self.assertNotIn("материалы.txt", html)
        self.assertNotIn("исходник.txt", html)
        self.assertEqual(self.client.get(f"/s/{tok}/f/{res}").status_code, 200)
        for x in (mat, src):
            self.assertEqual(self.client.get(f"/s/{tok}/f/{x}").status_code, 404)
            self.assertEqual(self.client.get(f"/s/{tok}/f/{x}/raw").status_code, 404)
            self.assertEqual(self.client.post(f"/s/{tok}/file/{x}/approve").status_code, 404)
            self.assertEqual(self.client.post(f"/s/{tok}/file/{x}/reject").status_code, 404)
            self.assertEqual(self.client.post(f"/s/{tok}/annotate/{x}", data={"text": "x"}).status_code, 404)

    def test_client_card_hides_expired_portal_link(self):
        cid = self._client("Клиент истёкшей ссылки")
        portal = self._portal(cid)
        old = (date.today() - timedelta(days=400)).strftime("%Y-%m-%d %H:%M:%S")
        with appmod.app.app_context():
            appmod.db().execute("UPDATE clients SET portal_token_at=? WHERE id=?", (old, cid)); appmod.db().commit()
        html = self.client.get(f"/client/{cid}?portal=1").get_data(as_text=True)
        self.assertNotIn(f"/c/{portal}", html)
        self.assertIn("Срок последней ссылки истёк", html)
        with appmod.app.app_context():
            tok = appmod.db().execute("SELECT portal_token FROM clients WHERE id=?", (cid,)).fetchone()[0]
        self.assertEqual(tok, portal)

    # --- сообщения и готовые работы ---
    def test_cabinet_messages_and_work_review(self):
        cid = self._client("Клиент отзывов")
        portal = self._portal(cid)
        oid = self._order("Заказ отзывов", client_id=cid, client="Клиент отзывов", amount=100)
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        fid = self._file(oid, "result", "макет.png", png)

        # сообщение клиента
        r = self.client.post(f"/c/{portal}/order/{oid}/message", data={"text": "Когда будет готово?"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            m = appmod.db().execute("SELECT * FROM messages WHERE order_id=? ORDER BY id DESC LIMIT 1", (oid,)).fetchone()
            self.assertEqual(m["author_type"], "client")
            self.assertEqual(m["author_name"], "Клиент отзывов")
            self.assertEqual(m["text"], "Когда будет готово?")
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Когда будет готово?", html)

        # одобрение файла
        r = self.client.post(f"/c/{portal}/order/{oid}/file/{fid}/approve")
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            self.assertEqual(appmod.db().execute("SELECT approval FROM files WHERE id=?", (fid,)).fetchone()[0], "approved")

        # отклонение и замечание на макете
        r = self.client.post(f"/c/{portal}/order/{oid}/file/{fid}/reject")
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            self.assertEqual(appmod.db().execute("SELECT approval FROM files WHERE id=?", (fid,)).fetchone()[0], "rejected")
        r = self.client.post(f"/c/{portal}/order/{oid}/annotate/{fid}",
                             data={"text": "Поправить цвет", "x": "30", "y": "40"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            a = appmod.db().execute("SELECT * FROM annotations WHERE order_id=? AND file_id=?", (oid, fid)).fetchone()
            self.assertIsNotNone(a)
            self.assertEqual(a["author_type"], "client")
            self.assertEqual(a["text"], "Поправить цвет")
            self.assertAlmostEqual(a["x"], 30.0)
            self.assertAlmostEqual(a["y"], 40.0)
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Поправить цвет", html)

        # скачивание и просмотр изображения
        r = self.client.get(f"/c/{portal}/order/{oid}/f/{fid}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, png)
        r = self.client.get(f"/c/{portal}/order/{oid}/f/{fid}/raw")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, png)
        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")

    # --- оплата ---
    def test_cabinet_pay_redirects_to_payment_page(self):
        cid = self._client("Клиент оплаты")
        portal = self._portal(cid)
        oid = self._order("Заказ оплаты", client_id=cid, client="Клиент оплаты", amount=1000)
        r = self.client.get(f"/c/{portal}/order/{oid}/pay")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/pay/", r.headers["Location"])
        with appmod.app.app_context():
            pt = appmod.db().execute("SELECT pay_token FROM orders WHERE id=?", (oid,)).fetchone()[0]
        self.assertTrue(pt)
        self.assertTrue(r.headers["Location"].startswith(f"/pay/{pt}"))
        page = self.client.get(f"/pay/{pt}")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn("К оплате", html)
        self.assertIn("1 000,00", html)
        self.assertIn("Вернуться в личный кабинет", html)
        self.assertIn(f"/c/{portal}", html)
        # заказ уже оплачен — кнопка ведёт обратно в кабинет
        self._payment(oid, 1000)
        r = self.client.get(f"/c/{portal}/order/{oid}/pay", follow_redirects=True)
        self.assertIn("Заказ уже оплачен", r.get_data(as_text=True))

    def test_cabinet_page_has_no_pay_button_when_paid(self):
        cid = self._client("Клиент без долга")
        portal = self._portal(cid)
        oid = self._order("Оплаченный заказ", client_id=cid, client="Клиент без долга", amount=1500)
        self._payment(oid, 1500)
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertNotIn(f"/c/{portal}/order/{oid}/pay", html)
        self.assertIn("Заказ оплачен", html)

    def test_cabinet_pending_review_counter(self):
        cid = self._client("Клиент проверки")
        portal = self._portal(cid)
        oid = self._order("Заказ проверки", client_id=cid, client="Клиент проверки", amount=100)
        fid = self._file(oid, "result", "вариант.png", b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        self._file(oid, "result", "старый.png", b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        html = self.client.get(f"/c/{portal}").get_data(as_text=True)
        self.assertIn("Ждут вашего одобрения: 2", html)
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("ждут вашего решения: 2", html)
        self.assertIn("Отклонить файл?", html)
        self.assertIn("p-scroll", html)
        # после одобрения счётчик уменьшается
        self.client.post(f"/c/{portal}/order/{oid}/file/{fid}/approve")
        html = self.client.get(f"/c/{portal}").get_data(as_text=True)
        self.assertIn("Ждут вашего одобрения: 1", html)

    def test_pay_page_has_cabinet_link_only_when_portal_works(self):
        cid = self._client("Клиент оплаты 2")
        portal = self._portal(cid)
        oid = self._order("Заказ оплаты 2", client_id=cid, client="Клиент оплаты 2", amount=500)
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            pt = appmod.ensure_pay_token(o)
        html = self.client.get(f"/pay/{pt}").get_data(as_text=True)
        self.assertIn(f"/c/{portal}", html)
        old = (date.today() - timedelta(days=400)).strftime("%Y-%m-%d %H:%M:%S")
        with appmod.app.app_context():
            appmod.db().execute("UPDATE clients SET portal_token_at=? WHERE id=?", (old, cid)); appmod.db().commit()
        html = self.client.get(f"/pay/{pt}").get_data(as_text=True)
        self.assertNotIn("Вернуться в личный кабинет", html)

    def test_cabinet_links_use_request_host_in_tests(self):
        cid = self._client("Клиент ссылки")
        self._portal(cid)
        html = self.client.get(f"/client/{cid}?portal=1").get_data(as_text=True)
        self.assertIn("http://localhost/c/", html)

    def test_public_links_use_base_host(self):
        cid = self._client("Клиент ссылок 2")
        self._portal(cid)
        oid = self._order("Заказ ссылок", client_id=cid, client="Клиент ссылок 2", amount=100)
        html = self.client.get(f"/order/{oid}").get_data(as_text=True)
        self.assertIn("http://localhost/s/", html)
        self.assertNotIn("http://127.0.0.1", html)
        with appmod.app.test_request_context("/"):
            texts = appmod.message_templates(appmod.get_order(oid))
        self.assertIn("http://localhost/s/", " ".join(texts.values()))
        html = self.client.get("/settings/notifications").get_data(as_text=True)
        self.assertIn("http://localhost/pay/yookassa/callback", html)

    # --- ссылка для менеджера ---
    def test_client_card_shows_qr_code(self):
        cid = self._client("Клиент QR")
        r = self.client.get(f"/client/{cid}?portal=1")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("QR-код", html)
        self.assertIn(f"/client/{cid}/portal/qr.png", html)
        r = self.client.get(f"/client/{cid}/portal/qr.png")
        if appmod.qr_png("test") is None:
            self.assertEqual(r.status_code, 404)
        else:
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.mimetype, "image/png")


if __name__ == "__main__":
    unittest.main()
