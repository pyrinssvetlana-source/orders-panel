import unittest

import app as appmod


class SecurityTests(unittest.TestCase):
    """Права доступа, защита форм, пароли, суммы, снимки и обновления."""

    def setUp(self):
        import os
        self._ld = os.environ.get("LICENSE_DISABLED")
        os.environ["LICENSE_DISABLED"] = "1"
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET session_epoch=0 WHERE id=1")
            appmod.db().commit()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0

    def tearDown(self):
        import os
        if self._ld is None:
            os.environ.pop("LICENSE_DISABLED", None)
        else:
            os.environ["LICENSE_DISABLED"] = self._ld

    def _login(self, uid):
        with self.client.session_transaction() as s:
            s["uid"] = uid
            s["epoch"] = 0

    def _add_user(self, username, role, password="Пароль123"):
        with appmod.app.app_context():
            appmod.db().execute(
                "INSERT INTO users(username,full_name,password_hash,role) VALUES(?,?,?,?)",
                (username, username, appmod.generate_password_hash(password), role))
            appmod.db().commit()
            return appmod.db().execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()[0]

    def _drop_user(self, uid):
        with appmod.app.app_context():
            appmod.db().execute("DELETE FROM users WHERE id=?", (uid,))
            appmod.db().commit()

    def test_forms_have_csrf_field(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('name="_csrf"', html)
        self.assertIn('name="csrf"', html)

    def test_post_without_csrf_rejected(self):
        old = appmod.app.config["TESTING"]
        appmod.app.config["TESTING"] = False
        try:
            r = self.client.post("/filters/save", data={"name": "csrf-без-токена"})
            self.assertEqual(r.status_code, 403)
            self.assertIn("Доступ закрыт", r.get_data(as_text=True))
            html = self.client.get("/").get_data(as_text=True)
            token = html.split('name="_csrf" value="')[1].split('"')[0]
            r = self.client.post("/filters/save", data={"name": "csrf-с-токеном", "_csrf": token})
            self.assertEqual(r.status_code, 302)
        finally:
            appmod.app.config["TESTING"] = old
            with appmod.app.app_context():
                appmod.db().execute("DELETE FROM saved_filters WHERE name LIKE 'csrf-%'")
                appmod.db().commit()

    def test_pages_render_with_csrf_enabled(self):
        old = appmod.app.config["TESTING"]
        appmod.app.config["TESTING"] = False
        try:
            with appmod.app.app_context():
                oid = appmod.db().execute("SELECT id FROM orders ORDER BY id LIMIT 1").fetchone()[0]
            for path in ("/", "/board", "/tasks", "/clients", "/calendar", f"/order/{oid}"):
                r = self.client.get(path)
                self.assertEqual(r.status_code, 200, path)
                self.assertIn('name="_csrf"', r.get_data(as_text=True), path)
        finally:
            appmod.app.config["TESTING"] = old

    def test_worker_cannot_open_foreign_order(self):
        uid = self._add_user("sec_worker", "executor")
        try:
            with appmod.app.app_context():
                oid = appmod.db().execute("SELECT id FROM orders ORDER BY id LIMIT 1").fetchone()[0]
                appmod.db().execute("UPDATE orders SET assignee_id=1 WHERE id=?", (oid,))
                appmod.db().commit()
            self._login(uid)
            r = self.client.get(f"/order/{oid}")
            self.assertEqual(r.status_code, 403)
        finally:
            self._drop_user(uid)

    def test_viewer_cannot_change_data(self):
        uid = self._add_user("sec_viewer", "viewer")
        try:
            self._login(uid)
            r = self.client.post("/filters/save", data={"name": "viewer-test"})
            self.assertEqual(r.status_code, 403)
        finally:
            self._drop_user(uid)

    def test_short_password_rejected(self):
        r = self.client.post("/users/add", data={
            "username": "sec_short", "password": "1234567", "role": "executor"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            row = appmod.db().execute("SELECT 1 FROM users WHERE username='sec_short'").fetchone()
            self.assertIsNone(row)

    def test_parse_money_rounds_to_kopecks(self):
        self.assertEqual(appmod.parse_money("1 234,567"), 1234.57)
        self.assertEqual(round(appmod.parse_money("0,1") + appmod.parse_money("0,2"), 2), 0.3)
        self.assertIsNone(appmod.parse_money("мусор", default=None))

    def test_backup_verify(self):
        with appmod.app.app_context():
            snap = appmod.make_backup("test")
            self.assertIsNotNone(snap)
            ok, msg = appmod.verify_backup(snap)
            self.assertTrue(ok, msg)
            snap.unlink(missing_ok=True)
            folder = snap.with_suffix("")
            if folder.exists():
                import shutil
                shutil.rmtree(folder, ignore_errors=True)

    def test_json_post_needs_csrf_header(self):
        old = appmod.app.config["TESTING"]
        appmod.app.config["TESTING"] = False
        try:
            r = self.client.post("/ui/prefs", json={"items": {"sec_json": "1"}})
            self.assertEqual(r.status_code, 403)
            html = self.client.get("/").get_data(as_text=True)
            token = html.split('name="csrf" content="')[1].split('"')[0]
            r = self.client.post("/ui/prefs", json={"items": {"sec_json": "1"}},
                                 headers={"X-CSRF-Token": token})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.get_json()["ok"])
        finally:
            appmod.app.config["TESTING"] = old
            with appmod.app.app_context():
                appmod.db().execute("DELETE FROM ui_prefs WHERE key='sec_json'")
                appmod.db().commit()

    def test_manager_without_money_perm_is_limited(self):
        uid = self._add_user("sec_nomoney", "manager")
        try:
            with appmod.app.app_context():
                appmod.db().execute("UPDATE users SET permissions='delete' WHERE id=?", (uid,))
                appmod.db().commit()
            self._login(uid)
            old = appmod.app.config["TESTING"]
            appmod.app.config["TESTING"] = False
            try:
                self.assertEqual(self.client.get("/dashboard").status_code, 403)
                self.assertEqual(self.client.get("/reports").status_code, 403)
                self.assertEqual(self.client.get("/").status_code, 200)
            finally:
                appmod.app.config["TESTING"] = old
        finally:
            self._drop_user(uid)

    def test_role_sections_closed(self):
        uid = self._add_user("sec_exec", "executor")
        try:
            self._login(uid)
            for path in ("/settings", "/users", "/security", "/diagnostics"):
                self.assertEqual(self.client.get(path).status_code, 403, path)
            self.assertEqual(self.client.get("/owner").status_code, 403)
        finally:
            self._drop_user(uid)

    def test_dates_single_format(self):
        self.assertEqual(appmod.fmt_date("2026-12-10"), "10.12.2026")
        self.assertEqual(appmod.fmt_date("2026-12-10 15:30:00"), "10.12.2026")
        self.assertEqual(appmod.fmt_date("10.12.2026 15:30"), "10.12.2026")
        self.assertEqual(appmod.fmt_date(""), "—")
        html = self.client.get("/").get_data(as_text=True)
        self.assertNotIn("2000-01-01", html)

    def test_desktop_notify_escapes_xml(self):
        xml = appmod.toast_xml("A & B", "<текст>")
        self.assertIn("A &amp; B", xml)
        self.assertIn("&lt;текст&gt;", xml)
        appmod.desktop_notify("тест", "текст")      # в TESTING ничего не запускает

    def test_qr_png_for_pay_link(self):
        with appmod.app.app_context():
            appmod.g.user = {"id": 1, "role": "manager", "username": "admin"}
            cur = appmod.db().execute("INSERT INTO orders(title,created,created_iso,status,folder,amount,pay_token) "
                                      "VALUES('тест qr',?,?,'Новый','',500,'tok-qr-sec')",
                                      (appmod.now(), appmod.iso_now()))
            oid = cur.lastrowid; appmod.db().commit()
        try:
            old = appmod.load_settings
            appmod.load_settings = lambda: {"PAY_LINK_TEMPLATE": "https://pay.example/{order}?sum={sum}"}
            try:
                r = self.client.get("/pay/tok-qr-sec/qr.png")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.mimetype, "image/png")
                self.assertTrue(r.get_data().startswith(b"\x89PNG"))
                page = self.client.get("/pay/tok-qr-sec").get_data(as_text=True)
                self.assertIn("qr.png", page)
            finally:
                appmod.load_settings = old
        finally:
            with appmod.app.app_context():
                appmod.db().execute("DELETE FROM orders WHERE id=?", (oid,))
                appmod.db().commit()

    def test_sleeping_clients_filter(self):
        with appmod.app.app_context():
            cur = appmod.db().execute("INSERT INTO clients(name,created) VALUES('Спящий тест',?)",
                                      (appmod.now(),))
            cid = cur.lastrowid
            appmod.db().execute("INSERT INTO orders(title,client_id,created,created_iso,status,folder) "
                                "VALUES('старый',?,?,?,'Выполнен','')",
                                (cid, appmod.now(), "2020-01-01 10:00:00"))
            appmod.db().commit()
        try:
            html = self.client.get("/clients?sleep=60").get_data(as_text=True)
            self.assertIn("Спящий тест", html)
            html2 = self.client.get("/clients?sleep=60&q=Тестовый").get_data(as_text=True)
            self.assertNotIn("Спящий тест", html2)
        finally:
            with appmod.app.app_context():
                appmod.db().execute("DELETE FROM orders WHERE client_id=?", (cid,))
                appmod.db().execute("DELETE FROM clients WHERE id=?", (cid,))
                appmod.db().commit()

    def test_old_logs_are_cleaned(self):
        with appmod.app.app_context():
            appmod.db().execute(
                "INSERT INTO audit(at,action,entity) VALUES('2000-01-01 00:00:00','old','test')")
            appmod.db().execute(
                "INSERT INTO login_log(at,username,ok) VALUES('2000-01-01 00:00:00','old',0)")
            appmod.db().commit()
        appmod.cleanup_old_logs()
        with appmod.app.app_context():
            self.assertIsNone(appmod.db().execute("SELECT 1 FROM audit WHERE action='old'").fetchone())
            self.assertIsNone(appmod.db().execute("SELECT 1 FROM login_log WHERE username='old'").fetchone())

    def test_update_check_sees_newer_version(self):
        import base64, hashlib, json
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        priv = Ed25519PrivateKey.generate()
        old_pub = appmod.UPDATE_PUBLIC_KEY_B64
        appmod.UPDATE_PUBLIC_KEY_B64 = base64.b64encode(priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw)).decode("ascii")
        upd = appmod.UPDATE_DIR
        upd.mkdir(parents=True, exist_ok=True)
        exe = upd / "new.exe"
        exe.write_bytes(b"test")
        meta = {"version": "99.0.0", "exe": "new.exe",
                "exe_sha256": hashlib.sha256(b"test").hexdigest()}
        raw = json.dumps(meta, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        meta["sig"] = appmod._b64url(priv.sign(raw))
        (upd / "version.json").write_text(json.dumps(meta), encoding="utf-8")
        try:
            found = appmod.check_for_update()
            self.assertIsNotNone(found)
            self.assertEqual(found[0], "99.0.0")
            self.assertEqual(found[1].name, "new.exe")
            # подменённый exe отклоняется
            exe.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                appmod.check_for_update()
            # без подписи обновление не принимается
            unsigned = {k: v for k, v in meta.items() if k != "sig"}
            (upd / "version.json").write_text(json.dumps(unsigned), encoding="utf-8")
            exe.write_bytes(b"test")
            with self.assertRaises(ValueError):
                appmod.check_for_update()
        finally:
            appmod.UPDATE_PUBLIC_KEY_B64 = old_pub
            exe.unlink(missing_ok=True)
            (upd / "version.json").unlink(missing_ok=True)
            (upd / "version.txt").unlink(missing_ok=True)

    def test_update_without_meta_is_ignored(self):
        upd = appmod.UPDATE_DIR
        upd.mkdir(parents=True, exist_ok=True)
        (upd / "version.txt").write_text("99.0.0\nnew.exe\n", encoding="utf-8")
        exe = upd / "new.exe"
        exe.write_bytes(b"test")
        try:
            self.assertIsNone(appmod.check_for_update())
        finally:
            exe.unlink(missing_ok=True)
            (upd / "version.txt").unlink(missing_ok=True)

    def test_worker_search_does_not_leak_foreign_files_and_messages(self):
        uid = self._add_user("sec_searcher", "executor")
        oid = None
        try:
            with appmod.app.app_context():
                cur = appmod.db().execute(
                    "INSERT INTO orders(title,created,created_iso,status,folder,assignee_id) "
                    "VALUES('чужой заказ',?,?,'Новый','',1)", (appmod.now(), appmod.iso_now()))
                oid = cur.lastrowid
                appmod.db().execute(
                    "INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                    (oid, "material", "secret-file-xyz.txt", 1, appmod.now()))
                appmod.db().execute(
                    "INSERT INTO messages(order_id,author_type,author_name,text,created) VALUES(?,?,?,?,?)",
                    (oid, "client", "Клиент", "secret-msg-xyz", appmod.now()))
                appmod.db().commit()
            with appmod.app.app_context():
                appmod.g.user = {"id": uid, "role": "executor", "username": "sec_searcher"}
                self.assertEqual(appmod.search_rows("secret-msg-xyz"), [])
                self.assertEqual(appmod.search_rows("secret-file-xyz"), [])
        finally:
            self._drop_user(uid)
            if oid:
                with appmod.app.app_context():
                    appmod.db().execute("DELETE FROM messages WHERE order_id=?", (oid,))
                    appmod.db().execute("DELETE FROM files WHERE order_id=?", (oid,))
                    appmod.db().execute("DELETE FROM orders WHERE id=?", (oid,))
                    appmod.db().commit()

    def test_pay_link_expires_and_can_be_renewed(self):
        from datetime import datetime, timedelta
        old_at = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
        with appmod.app.app_context():
            cur = appmod.db().execute(
                "INSERT INTO orders(title,created,created_iso,status,folder,amount,pay_token,pay_token_at) "
                "VALUES('старая ссылка',?,?,'Новый','',500,'tok-old-xyz',?)",
                (appmod.now(), appmod.iso_now(), old_at))
            oid = cur.lastrowid
            appmod.db().commit()
        try:
            self.assertIn("Ссылка устарела", self.client.get("/pay/tok-old-xyz").get_data(as_text=True))
            self.assertEqual(self.client.get("/pay/tok-old-xyz/qr.png").status_code, 410)
            r = self.client.post(f"/order/{oid}/pay_new")
            self.assertEqual(r.status_code, 302)
            with appmod.app.app_context():
                new_tok = appmod.db().execute("SELECT pay_token FROM orders WHERE id=?", (oid,)).fetchone()[0]
            self.assertNotEqual(new_tok, "tok-old-xyz")
            self.assertEqual(self.client.get("/pay/tok-old-xyz").status_code, 404)
            self.assertEqual(self.client.get(f"/pay/{new_tok}").status_code, 200)
        finally:
            with appmod.app.app_context():
                appmod.db().execute("DELETE FROM orders WHERE id=?", (oid,))
                appmod.db().commit()

    def test_new_order_draft_saved_on_error(self):
        r = self.client.post("/new", data={"title": "  ", "description": "черновик-xyz",
                                             "deadline": "2030-01-02", "new_client": "Новый клиент"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("new=1", r.headers.get("Location", ""))
        html = self.client.get("/?new=1").get_data(as_text=True)
        self.assertIn("черновик-xyz", html)
        self.assertIn("showModal()", html)
        self.assertIn("Новый клиент", html)


if __name__ == "__main__":
    unittest.main()
