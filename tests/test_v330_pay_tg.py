"""3.30: онлайн-оплата ЮKassa и Telegram клиента."""
import os
import shutil
import unittest

import app as appmod


class PayTgTests(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in
                     ("YOOKASSA_SHOP_ID", "YOOKASSA_SECRET_KEY", "TELEGRAM_BOT_TOKEN",
                      "TELEGRAM_BOT_USERNAME", "TELEGRAM_CHAT_ID", "LICENSE_DISABLED")}
        os.environ["LICENSE_DISABLED"] = "1"
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET session_epoch=0 WHERE id=1"); appmod.db().commit()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0
        self.created = []

    def tearDown(self):
        with appmod.app.app_context():
            db = appmod.db()
            for oid in self.created:
                o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
                if o:
                    try: shutil.rmtree(appmod.order_base(o), ignore_errors=True)
                    except Exception: pass
                    for t in ("payments", "online_payments", "client_outbox", "client_tg_links", "audit", "share_access", "files"):
                        try: db.execute(f"DELETE FROM {t} WHERE order_id=?", (oid,))
                        except Exception: pass
                    db.execute("DELETE FROM orders WHERE id=?", (oid,))
            db.commit()
        for k, v in self._env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v

    def _order(self, **kw):
        with appmod.app.app_context():
            now = appmod.iso_now()
            f = {"title": "Онлайн-оплата", "status": "Новый", "folder": "", "created": appmod.now(),
                 "created_iso": now, "updated_at": now, "amount": 5000}
            f.update(kw)
            cur = appmod.db().execute(f"INSERT INTO orders({', '.join(f)}) VALUES({', '.join('?' for _ in f)})",
                                      list(f.values()))
            appmod.db().commit()
            oid = cur.lastrowid
        self.created.append(oid)
        return oid

    # --- ЮKassa ---
    def test_yookassa_payment_creates_and_confirms_once(self):
        os.environ["YOOKASSA_SHOP_ID"] = "123"
        os.environ["YOOKASSA_SECRET_KEY"] = "secret"
        calls = []

        def fake_http(method, path, payload=None):
            calls.append((method, path, payload))
            if method == "POST":
                self.assertEqual(payload["amount"]["value"], "5000.00")
                self.assertEqual(payload["amount"]["currency"], "RUB")
                return {"id": "pay-1", "status": "pending",
                        "confirmation": {"confirmation_url": "https://pay.test/redirect/1"}}
            return {"id": "pay-1", "status": "succeeded"}

        old = appmod.yk_http
        appmod.yk_http = fake_http
        try:
            oid = self._order()
            with appmod.app.app_context():
                o = appmod.get_order(oid)
                tok = appmod.ensure_pay_token(o, refresh=True)
            r = self.client.post(f"/pay/{tok}/yookassa")
            self.assertEqual(r.status_code, 302)
            self.assertEqual(r.headers["Location"], "https://pay.test/redirect/1")
            with appmod.app.app_context():
                row = appmod.db().execute("SELECT * FROM online_payments WHERE payment_id='pay-1'").fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["status"], "pending")
                self.assertEqual(appmod.order_paid(oid), 0)
            html = self.client.get(f"/pay/{tok}").get_data(as_text=True)
            self.assertIn("Оплатить картой", html)
            # вебхук: статус перепроверяется через API, оплата добавляется один раз
            r = self.client.post("/pay/yookassa/callback", json={"event": "payment.succeeded",
                                                                 "object": {"id": "pay-1", "status": "succeeded"}})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.get_json()["ok"], True)
            with appmod.app.app_context():
                self.assertEqual(appmod.order_paid(oid), 5000)
                n = appmod.db().execute("SELECT COUNT(*) FROM payments WHERE order_id=?", (oid,)).fetchone()[0]
                self.assertEqual(n, 1)
                self.assertEqual(appmod.get_order(oid)["status"], "Новый")
            r = self.client.post("/pay/yookassa/callback", json={"event": "payment.succeeded", "object": {"id": "pay-1"}})
            self.assertEqual(r.status_code, 200)
            with appmod.app.app_context():
                n = appmod.db().execute("SELECT COUNT(*) FROM payments WHERE order_id=?", (oid,)).fetchone()[0]
                self.assertEqual(n, 1, "повторный вебхук добавил второй платёж")
            # менеджер видит кнопку проверки оплаты на заказе
            html = self.client.get(f"/order/{oid}").get_data(as_text=True)
            self.assertIn("Проверить оплату", html)
        finally:
            appmod.yk_http = old

    def test_yookassa_page_after_return_checks_payment(self):
        os.environ["YOOKASSA_SHOP_ID"] = "123"
        os.environ["YOOKASSA_SECRET_KEY"] = "secret"
        oid = self._order(amount=700)

        def fake_http(method, path, payload=None):
            if method == "POST":
                return {"id": "pay-2", "status": "pending", "confirmation": {"confirmation_url": "https://pay.test/2"}}
            return {"id": "pay-2", "status": "succeeded"}

        old = appmod.yk_http
        appmod.yk_http = fake_http
        try:
            with appmod.app.app_context():
                tok = appmod.ensure_pay_token(appmod.get_order(oid), refresh=True)
            self.assertEqual(self.client.post(f"/pay/{tok}/yookassa").status_code, 302)
            r = self.client.get(f"/pay/{tok}?check=1")
            self.assertEqual(r.status_code, 200)
            with appmod.app.app_context():
                self.assertEqual(appmod.order_paid(oid), 700)
        finally:
            appmod.yk_http = old

    # --- Telegram клиента ---
    def test_client_telegram_link_and_auto_notify(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "123456:ABCdef"
        os.environ["TELEGRAM_BOT_USERNAME"] = "test_orders_bot"
        sent = []
        old_send, old_auto = appmod.telegram_send, appmod.auto_notify_enabled
        appmod.telegram_send = lambda chat, text, token=None: (sent.append((str(chat), text)) or (True, None))
        appmod.auto_notify_enabled = lambda: (True, ["Выполнен"])
        try:
            with appmod.app.app_context():
                cid = appmod.db().execute("INSERT INTO clients(name,created) VALUES(?,?)",
                                          ("ТГ Клиент", appmod.now())).lastrowid
                appmod.db().commit()
            oid = self._order(client_id=cid, client="ТГ Клиент")
            with appmod.app.app_context():
                o = appmod.get_order(oid)
                link = appmod.tg_link_url(o)
                self.assertIn("https://t.me/test_orders_bot?start=o", link)
                code = link.split("-", 1)[1]
                itok = appmod.intake_token()
            # чужой код отклоняется
            bad = {"message": {"text": f"/start o{oid}-0000000000", "chat": {"id": "777"}}}
            r = self.client.post(f"/intake/{itok}", json=bad)
            self.assertEqual(r.status_code, 200)
            with appmod.app.app_context():
                self.assertFalse(appmod.tg_order_chats(oid))
            self.assertTrue(any("неверна" in t for _c, t in sent), "на неверный код не ушёл отказ")
            n_before = len(sent)
            # правильный код привязывает чат и шлёт приветствие со ссылкой
            msg = {"message": {"text": f"/start o{oid}-{code}", "chat": {"id": "555"},
                               "from": {"id": 555, "first_name": "Клиент"}}}
            r = self.client.post(f"/intake/{itok}", json=msg)
            self.assertEqual(r.status_code, 200)
            with appmod.app.app_context():
                self.assertEqual(appmod.tg_order_chats(oid), ["555"])
                self.assertEqual(len(sent), n_before + 1)
                self.assertIn("/s/", sent[-1][1])
                self.assertEqual(sent[-1][0], "555")
                # общий /start от клиента не должен попадать в команды менеджера
                html = self.client.get(f"/order/{oid}").get_data(as_text=True)
                self.assertIn("Откройте бота по ссылке", html)
                # смена статуса отправляет текст клиенту в Telegram
                o = appmod.get_order(oid)
                with appmod.app.test_request_context("/"):
                    appmod.auto_notify_order(o, "Новый", "Выполнен")
                self.assertTrue(any(c == "555" and "Заказ" in t for c, t in sent))
                ev = appmod.db().execute("SELECT * FROM client_outbox WHERE order_id=? AND channel='tg'", (oid,)).fetchone()
                self.assertIsNotNone(ev)
                self.assertEqual(ev["status"], "ok")
            # ручная отправка из окна «Клиенту» тоже уходит в привязанный чат
            n0 = len(sent)
            r = self.client.post(f"/order/{oid}/notify", data={"channel": "tg", "event": "custom", "text": "Привет!"})
            self.assertEqual(r.status_code, 302)
            self.assertTrue(any(c == "555" and "Привет!" in t for c, t in sent[n0:]))
            with appmod.app.app_context():
                appmod.db().execute("DELETE FROM clients WHERE id=?", (cid,)); appmod.db().commit()
        finally:
            appmod.telegram_send, appmod.auto_notify_enabled = old_send, old_auto


if __name__ == "__main__":
    unittest.main()
