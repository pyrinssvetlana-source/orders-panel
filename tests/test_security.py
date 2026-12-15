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
        upd = appmod.UPDATE_DIR
        upd.mkdir(parents=True, exist_ok=True)
        (upd / "version.txt").write_text("99.0.0\nnew.exe\n", encoding="utf-8")
        exe = upd / "new.exe"
        exe.write_bytes(b"test")
        try:
            found = appmod.check_for_update()
            self.assertIsNotNone(found)
            self.assertEqual(found[0], "99.0.0")
            self.assertEqual(found[1].name, "new.exe")
        finally:
            exe.unlink(missing_ok=True)
            (upd / "version.txt").unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
