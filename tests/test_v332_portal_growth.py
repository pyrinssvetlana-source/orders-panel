"""3.33: развитие личного кабинета клиента.

Проверяет вход по коду, сотрудников клиента, согласование КП, приёмку всех работ,
частичную оплату и рассрочку, этапы, версии, документы, ZIP, отзывы, публичные
ссылки на работы, аналитику и уведомления в кабинете.
"""
import io
import shutil
import unittest
import zipfile
from datetime import date, timedelta

import app as appmod


class PortalGrowthTests(unittest.TestCase):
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
                          "share_access", "annotations", "messages", "tasks", "client_outbox",
                          "order_feedback", "file_shares"):
                    try: db.execute(f"DELETE FROM {t} WHERE order_id=?", (oid,))
                    except Exception: pass
                db.execute("DELETE FROM orders WHERE id=?", (oid,))
            for cid in self.clients:
                db.execute("DELETE FROM share_access WHERE token IN (SELECT portal_token FROM clients WHERE id=?)", (cid,))
                db.execute("DELETE FROM portal_users WHERE client_id=?", (cid,))
                db.execute("DELETE FROM clients WHERE id=?", (cid,))
            db.execute("DELETE FROM rate_events")
            db.commit()
        with self.client.session_transaction() as s:
            s.pop("portal", None)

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

    def _payment(self, oid, amount):
        with appmod.app.app_context():
            appmod.db().execute("INSERT INTO payments(order_id,amount,note,who,created) VALUES(?,?,?,?,?)",
                                (oid, amount, "тест", "Тест", appmod.now())); appmod.db().commit()

    # --- вход по коду и сотрудники клиента ---
    def test_login_page_without_studio_session(self):
        # без входа сотрудника /c — публичная страница входа клиента, а не переход на /login
        with self.client.session_transaction() as s:
            s.clear()
        r = self.client.get("/c")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Вход в личный кабинет", r.get_data(as_text=True))
        r = self.client.post("/c", data={"code": "ZZZZZZ"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Код не подходит", r.get_data(as_text=True))
        self.assertTrue(appmod.public_form_path("/c"))
        self.assertFalse(appmod.public_form_path("/client/1"))
        with self.client.session_transaction() as s:
            s["uid"] = 1; s["epoch"] = 0

    def test_login_by_code_and_expired_link_access(self):
        cid = self._client("Клиент кода")
        portal = self._portal(cid)
        oid = self._order("Заказ кода", client_id=cid, client="Клиент кода", amount=100)
        html = self.client.get(f"/client/{cid}?portal=1").get_data(as_text=True)
        with appmod.app.app_context():
            code = appmod.db().execute("SELECT portal_code FROM clients WHERE id=?", (cid,)).fetchone()[0]
        self.assertTrue(code)
        self.assertIn(code, html)
        # неверный код (без входа сотрудника в том же браузере)
        with self.client.session_transaction() as s:
            s.clear()
        r = self.client.post("/c", data={"code": "ZZZZZZ"})
        self.assertNotEqual(r.status_code, 302)
        self.assertIn("Код не подходит", r.get_data(as_text=True))
        # верный код — вход и переход в кабинет
        r = self.client.post("/c", data={"code": code.lower()})
        self.assertEqual(r.status_code, 302)
        self.assertIn(f"/c/{portal}", r.headers["Location"])
        self.assertEqual(self.client.get(f"/c/{portal}/order/{oid}").status_code, 200)
        # ссылка истекла, но вход по коду работает
        old = (date.today() - timedelta(days=400)).strftime("%Y-%m-%d %H:%M:%S")
        with appmod.app.app_context():
            appmod.db().execute("UPDATE clients SET portal_token_at=? WHERE id=?", (old, cid)); appmod.db().commit()
        r = self.client.get(f"/c/{portal}/order/{oid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Заказ кода", r.get_data(as_text=True))
        # без входа по коду истёкшая ссылка по-прежнему закрыта
        self.client.post("/c/logout")
        r = self.client.get(f"/c/{portal}/order/{oid}")
        self.assertIn("Ссылка устарела", r.get_data(as_text=True))

    def test_client_portal_users(self):
        cid = self._client("ООО Клиент")
        portal = self._portal(cid)
        oid = self._order("Заказ компании", client_id=cid, client="ООО Клиент", amount=100)
        r = self.client.post(f"/client/{cid}/portal/users/add", data={"name": "Мария", "role": "Бухгалтер"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            u = appmod.db().execute("SELECT * FROM portal_users WHERE client_id=?", (cid,)).fetchone()
        self.assertEqual(u["name"], "Мария")
        self.assertTrue(u["code"])
        self.client.post("/c/logout")
        r = self.client.post("/c", data={"code": u["code"]})
        self.assertEqual(r.status_code, 302)
        self.assertIn(f"/c/{portal}", r.headers["Location"])
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Мария", html)
        self.client.post(f"/c/{portal}/order/{oid}/message", data={"text": "Вопрос от бухгалтера"})
        with appmod.app.app_context():
            m = appmod.db().execute("SELECT * FROM messages WHERE order_id=? ORDER BY id DESC LIMIT 1", (oid,)).fetchone()
            self.assertEqual(m["author_name"], "Мария")
        # новый код клиента закрывает старый
        with appmod.app.app_context():
            old_code = appmod.db().execute("SELECT portal_code FROM clients WHERE id=?", (cid,)).fetchone()[0]
        self.client.post(f"/client/{cid}/portal/code")
        with appmod.app.app_context():
            new_code = appmod.db().execute("SELECT portal_code FROM clients WHERE id=?", (cid,)).fetchone()[0]
        self.assertNotEqual(old_code, new_code)
        self.assertIsNone(appmod.portal_code_login(old_code))
        # удаление сотрудника
        self.client.post(f"/client/{cid}/portal/users/{u['id']}/delete")
        with appmod.app.app_context():
            self.assertIsNone(appmod.db().execute("SELECT * FROM portal_users WHERE id=?", (u["id"],)).fetchone())

    # --- согласование КП ---
    def test_quote_approval_and_revision(self):
        cid = self._client("Клиент КП")
        portal = self._portal(cid)
        oid = self._order("Заказ КП", client_id=cid, client="Клиент КП", amount=5000)
        with appmod.app.app_context():
            appmod.db().execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)",
                                (oid, "Логотип", 1, 5000)); appmod.db().commit()
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Согласовать состав и сумму", html)
        self.assertEqual(self.client.post(f"/c/{portal}/order/{oid}/quote/approve").status_code, 302)
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            self.assertEqual(o["quote_client_status"], "approved")
            self.assertAlmostEqual(o["quote_client_total"], 5000.0)
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Состав и сумма согласованы", html)
        html = self.client.get(f"/order/{oid}").get_data(as_text=True)
        self.assertIn("согласовал состав работ", html)
        # сумма изменилась — нужно согласовать заново
        with appmod.app.app_context():
            appmod.db().execute("UPDATE quote_items SET price=6500 WHERE order_id=?", (oid,)); appmod.db().commit()
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Состав работ изменился", html)
        # клиент просит правки
        r = self.client.post(f"/c/{portal}/order/{oid}/quote/revise", data={"note": "Убрать визитку"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            self.assertEqual(o["quote_client_status"], "revision")
            self.assertEqual(o["quote_client_note"], "Убрать визитку")
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Убрать визитку", html)

    # --- приёмка всех работ ---
    def test_approve_all_results(self):
        cid = self._client("Клиент приёмки")
        portal = self._portal(cid)
        oid = self._order("Заказ приёмки", client_id=cid, client="Клиент приёмки", amount=100)
        f1 = self._file(oid, "result", "работа_1.png", b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        f2 = self._file(oid, "result", "работа_2.png", b"\x89PNG\r\n\x1a\n" + b"1" * 16)
        mat = self._file(oid, "material", "материал.txt", b"m")
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Одобрить все работы", html)
        r = self.client.post(f"/c/{portal}/order/{oid}/approve-all")
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            db = appmod.db()
            self.assertEqual(db.execute("SELECT approval FROM files WHERE id=?", (f1,)).fetchone()[0], "approved")
            self.assertEqual(db.execute("SELECT approval FROM files WHERE id=?", (f2,)).fetchone()[0], "approved")
            self.assertEqual(db.execute("SELECT approval FROM files WHERE id=?", (mat,)).fetchone()[0], "pending")

    # --- оплата: часть суммы и рассрочка ---
    def test_partial_payment_and_installment(self):
        cid = self._client("Клиент частями")
        portal = self._portal(cid)
        oid = self._order("Заказ частями", client_id=cid, client="Клиент частями", amount=1000)
        r = self.client.get(f"/c/{portal}/order/{oid}/pay?amount=300")
        self.assertEqual(r.status_code, 302)
        self.assertIn("amount=300.00", r.headers["Location"])
        html = self.client.get(r.headers["Location"]).get_data(as_text=True)
        self.assertIn("300,00", html)
        self.assertIn("частичная оплата", html)
        # слишком большая сумма не принимается как частичная
        r = self.client.get(f"/c/{portal}/order/{oid}/pay?amount=99999")
        self.assertNotIn("amount=", r.headers["Location"])
        # отчёт об оплате части фиксирует именно эту сумму
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            pt = appmod.ensure_pay_token(o)
        self.client.post(f"/pay/{pt}/report", data={"amount": "300"})
        with appmod.app.app_context():
            s = appmod.db().execute("SELECT SUM(amount) FROM payments WHERE order_id=?", (oid,)).fetchone()[0]
            self.assertAlmostEqual(s, 300.0)
        # заявка на оплату частями
        r = self.client.post(f"/c/{portal}/order/{oid}/installment", data={"text": "двумя платежами"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            m = appmod.db().execute("SELECT * FROM messages WHERE order_id=? ORDER BY id DESC LIMIT 1", (oid,)).fetchone()
            self.assertIn("Прошу оплату частями", m["text"])
            self.assertIn("двумя платежами", m["text"])

    # --- этапы и ZIP ---
    def test_stages_progress_and_zip(self):
        cid = self._client("Клиент этапов")
        portal = self._portal(cid)
        oid = self._order("Заказ этапов", client_id=cid, client="Клиент этапов", amount=500)
        self._payment(oid, 500)
        self._file(oid, "result", "итог.png", b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Этапы заказа", html)
        self.assertIn("Заказ создан", html)
        self.assertIn("Готовые работы переданы", html)
        self.assertIn("Оплачено", html)
        self.assertIn("progress_pct" if False else "Готово: ", html)
        r = self.client.get(f"/c/{portal}/order/{oid}/files.zip")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "application/zip")
        z = zipfile.ZipFile(io.BytesIO(r.data))
        self.assertIn("итог.png", z.namelist())
        z.close()

    # --- версии и документы ---
    def test_versions_and_documents(self):
        cid = self._client("Клиент документов")
        portal = self._portal(cid)
        oid = self._order("Заказ документов", client_id=cid, client="Клиент документов", amount=100)
        fid = self._file(oid, "result", "макет.png", b"\x89PNG\r\n\x1a\n" + b"1" * 16)
        with appmod.app.app_context():
            o = appmod.db().execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            vdir = appmod.kind_dir(o, "result") / ".versions"; vdir.mkdir(exist_ok=True)
            vp = vdir / "макет.png.v1"; vp.write_bytes(b"old-version")
            vid = appmod.db().execute(
                "INSERT INTO file_versions(file_id,version,name,size,uploaded,path) VALUES(?,?,?,?,?,?)",
                (fid, 1, "макет.png", 11, appmod.now(), str(vp))).lastrowid
            appmod.db().commit()
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("История версий", html)
        r = self.client.get(f"/c/{portal}/order/{oid}/f/{fid}/v/{vid}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, b"old-version")
        # документ для клиента
        doc = self._file(oid, "document", "чек.pdf", b"%PDF-1.4 test")
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("чек.pdf", html)
        r = self.client.get(f"/c/{portal}/order/{oid}/doc/{doc}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, b"%PDF-1.4 test")
        # материалы и исходники клиенту по-прежнему закрыты
        mat = self._file(oid, "material", "нельзя.txt", b"x")
        src = self._file(oid, "source", "тоже_нельзя.txt", b"y")
        self.assertEqual(self.client.get(f"/c/{portal}/order/{oid}/doc/{mat}").status_code, 404)
        self.assertEqual(self.client.get(f"/c/{portal}/order/{oid}/doc/{src}").status_code, 404)
        self.assertEqual(self.client.get(f"/c/{portal}/order/{oid}/f/{mat}/v/{vid}").status_code, 404)
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertNotIn("нельзя.txt", html)

    # --- отзыв ---
    def test_feedback_after_completion(self):
        cid = self._client("Клиент отзыва")
        portal = self._portal(cid)
        oid = self._order("Заказ отзыва", client_id=cid, client="Клиент отзыва", amount=100, status="В работе")
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertNotIn("Оценка работы", html)
        self.client.post(f"/c/{portal}/order/{oid}/feedback", data={"rating": "5", "text": "отлично"})
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertNotIn("Ваша оценка", html)
        with appmod.app.app_context():
            appmod.db().execute("UPDATE orders SET status='Выполнен' WHERE id=?", (oid,)); appmod.db().commit()
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Оценка работы", html)
        r = self.client.post(f"/c/{portal}/order/{oid}/feedback", data={"rating": "4", "text": "Хорошо, но долго"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            fb = appmod.db().execute("SELECT * FROM order_feedback WHERE order_id=?", (oid,)).fetchone()
            self.assertEqual(fb["rating"], 4)
            self.assertEqual(fb["text"], "Хорошо, но долго")
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Хорошо, но долго", html)
        html = self.client.get(f"/order/{oid}").get_data(as_text=True)
        self.assertIn("Отзыв клиента", html)
        self.assertIn("Хорошо, но долго", html)
        # повторный отзыв обновляет, а не дублирует
        self.client.post(f"/c/{portal}/order/{oid}/feedback", data={"rating": "5", "text": "Всё отлично"})
        with appmod.app.app_context():
            n = appmod.db().execute("SELECT COUNT(*) FROM order_feedback WHERE order_id=?", (oid,)).fetchone()[0]
            self.assertEqual(n, 1)

    # --- публичная ссылка на согласование работы ---
    def test_file_share_public_link_and_revoke(self):
        cid = self._client("Клиент ссылки")
        portal = self._portal(cid)
        oid = self._order("Заказ ссылки", client_id=cid, client="Клиент ссылки", amount=100)
        png = b"\x89PNG\r\n\x1a\n" + b"5" * 32
        fid = self._file(oid, "result", "вариант.png", png)
        mat = self._file(oid, "material", "материал.txt", b"m")
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Создать временную ссылку", html)
        self.assertEqual(self.client.post(f"/c/{portal}/order/{oid}/file/{mat}/share").status_code, 404)
        r = self.client.post(f"/c/{portal}/order/{oid}/file/{fid}/share")
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            s = appmod.db().execute("SELECT * FROM file_shares WHERE file_id=?", (fid,)).fetchone()
        self.assertTrue(s["token"])
        # получатель ссылки не входит в программу: сессия сотрудника очищена
        with self.client.session_transaction() as sess:
            sess.clear()
        r = self.client.get(f"/r/{s['token']}")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("вариант.png", html)
        self.assertNotIn("Заказ ссылки", html)
        self.assertIn("noindex", r.headers.get("X-Robots-Tag", ""))
        self.assertIn("no-store", r.headers.get("Cache-Control", ""))
        r = self.client.get(f"/r/{s['token']}/f")
        self.assertEqual(r.data, png)
        self.assertEqual(self.client.get(f"/r/{s['token']}/raw").data, png)
        # клиент закрывает ссылку
        self.assertEqual(self.client.post(f"/c/{portal}/order/{oid}/share/{s['id']}/revoke").status_code, 302)
        self.assertEqual(self.client.get(f"/r/{s['token']}").status_code, 404)
        self.assertEqual(self.client.get(f"/r/нет-такой").status_code, 404)
        # без сессии сотрудника
        with self.client.session_transaction() as sess:
            sess.clear()
        self.assertEqual(self.client.get(f"/r/{s['token']}").status_code, 404)

    # --- права: документы только у менеджера, удалённый сотрудник теряет доступ ---
    def test_executor_cannot_upload_or_delete_documents(self):
        cid = self._client("Клиент документов 2")
        oid = self._order("Заказ документа 2", client_id=cid, client="Клиент документов 2", amount=100)
        doc = self._file(oid, "document", "акт.pdf", b"%PDF-1.4 test")
        with appmod.app.app_context():
            db = appmod.db()
            uid = db.execute("INSERT INTO users(username,full_name,password_hash,role) VALUES(?,?,?,?)",
                             ("doc_test_exec", "doc_test_exec",
                              appmod.generate_password_hash("Пароль123"), "executor")).lastrowid
            db.execute("UPDATE orders SET assignee_id=? WHERE id=?", (uid, oid)); db.commit()
        try:
            with self.client.session_transaction() as s:
                s["uid"] = uid; s["epoch"] = 0
            r = self.client.post(f"/order/{oid}/upload/document",
                                 data={"files": (io.BytesIO(b"%PDF"), "чёт.pdf")},
                                 content_type="multipart/form-data")
            self.assertEqual(r.status_code, 403)
            self.client.post(f"/order/{oid}/files/bulk", data={"action": "delete", "ids": str(doc)})
            with appmod.app.app_context():
                self.assertIsNotNone(appmod.db().execute("SELECT 1 FROM files WHERE id=?", (doc,)).fetchone())
        finally:
            with appmod.app.app_context():
                appmod.db().execute("DELETE FROM users WHERE id=?", (uid,)); appmod.db().commit()
            with self.client.session_transaction() as s:
                s["uid"] = 1; s["epoch"] = 0

    def test_removed_portal_user_loses_session(self):
        cid = self._client("Клиент удаления")
        portal = self._portal(cid)
        oid = self._order("Заказ удаления", client_id=cid, client="Клиент удаления", amount=100)
        self.client.post(f"/client/{cid}/portal/users/add", data={"name": "Пётр", "role": "Менеджер"})
        with appmod.app.app_context():
            u = appmod.db().execute("SELECT * FROM portal_users WHERE client_id=?", (cid,)).fetchone()
            old = (date.today() - timedelta(days=400)).strftime("%Y-%m-%d %H:%M:%S")
            appmod.db().execute("UPDATE clients SET portal_token_at=? WHERE id=?", (old, cid)); appmod.db().commit()
        self.client.post("/c/logout")
        self.client.post("/c", data={"code": u["code"]})
        self.assertEqual(self.client.get(f"/c/{portal}/order/{oid}").status_code, 200)
        self.client.post(f"/client/{cid}/portal/users/{u['id']}/delete")
        html = self.client.get(f"/c/{portal}/order/{oid}").get_data(as_text=True)
        self.assertIn("Ссылка устарела", html)

    # --- аналитика, мессенджеры, уведомления ---
    def test_client_card_analytics_messengers_and_notifications(self):
        cid = self._client("Клиент аналитики")
        portal = self._portal(cid)
        oid = self._order("Заказ аналитики", client_id=cid, client="Клиент аналитики", amount=1000)
        self._file(oid, "result", "работа.png", b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        self.client.get(f"/c/{portal}")
        self.client.get(f"/c/{portal}/order/{oid}")
        html = self.client.get(f"/client/{cid}?portal=1").get_data(as_text=True)
        self.assertIn("Открытий кабинета", html)
        self.assertIn("ждут одобрения работ: 1", html)
        self.assertIn("t.me/share", html)
        self.assertIn("wa.me", html)
        html = self.client.get(f"/c/{portal}").get_data(as_text=True)
        self.assertIn("Включить уведомления", html)
        self.assertIn("p-notify-key", html)
        self.assertIn("Уведомления в кабинете", html)


if __name__ == "__main__":
    unittest.main()
