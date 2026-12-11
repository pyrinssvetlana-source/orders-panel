"""Снимок, проверка и восстановление базы.

Проверяем полный путь: сделали снимок, испортили данные, восстановили,
данные вернулись. Работает только с временной папкой STORAGE_ROOT.
"""
import unittest

import app as appmod


class BackupTests(unittest.TestCase):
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

    def _client_exists(self, name):
        with appmod.app.app_context():
            return appmod.db().execute("SELECT 1 FROM clients WHERE name=?", (name,)).fetchone() is not None

    def test_snapshot_verify_and_restore(self):
        with appmod.app.app_context():
            appmod.create_client("Снимок до")
            zip_path = appmod.make_backup("test")
        self.assertIsNotNone(zip_path, "снимок не создался")
        self.assertTrue(zip_path.is_file())
        ok, msg = appmod.verify_backup(zip_path)
        self.assertTrue(ok, msg)

        # портим данные после снимка
        with appmod.app.app_context():
            appmod.db().execute("DELETE FROM clients WHERE name=?", ("Снимок до",))
            appmod.db().commit()
            appmod.create_client("Снимок после")
        self.assertFalse(self._client_exists("Снимок до"))

        r = self.client.post("/backups/restore", data={"name": zip_path.name})
        self.assertEqual(r.status_code, 302)

        self.assertTrue(self._client_exists("Снимок до"), "данные не вернулись из снимка")
        self.assertFalse(self._client_exists("Снимок после"), "в базе остались данные после снимка")

    def test_broken_snapshot_rejected(self):
        with appmod.app.app_context():
            zip_path = appmod.make_backup("test")
        self.assertIsNotNone(zip_path)
        zip_path.write_bytes(b"not a zip")
        ok, _ = appmod.verify_backup(zip_path)
        self.assertFalse(ok)
        r = self.client.post("/backups/restore", data={"name": zip_path.name})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            self.assertIsNotNone(appmod.db().execute("SELECT 1 FROM users").fetchone())


if __name__ == "__main__":
    unittest.main()
