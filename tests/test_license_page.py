"""Страница лицензий показывает строки, а не сырой словарь статуса.

Раньше шаблон выводил словарь info целиком: trial {'started': ..., 'days': ...}.
Тест ловит этот возврат. Владелец программы (id=1) работает без ключа.
"""
import re
import unittest
from datetime import datetime, timedelta

import app as appmod


class LicensePageTests(unittest.TestCase):
    def setUp(self):
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET role='owner' WHERE id=1")
            appmod.db().execute("UPDATE users SET session_epoch=0 WHERE id=1")
            # пробный период: начался 3 дня назад, срок 14 дней
            started = (datetime.now() - timedelta(days=3) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
            appmod.db().execute("DELETE FROM license_state")
            appmod.db().execute(
                "INSERT INTO license_state(id, trial_started_at, trial_days, machine_id, last_seen) VALUES(1,?,?,?,?)",
                (started, 14, appmod.machine_id(), started))
            appmod.db().commit()
        self.client = appmod.app.test_client()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0
        resp = self.client.get("/settings/license")
        self.status = resp.status_code
        self.page = resp.get_data(as_text=True)

    def test_page_opens(self):
        self.assertEqual(self.status, 200)

    def test_no_raw_dict(self):
        self.assertNotIn("{'", self.page)
        self.assertNotIn("'started':", self.page)
        self.assertNotIn("'days':", self.page)
        self.assertNotIn("'left':", self.page)

    def test_owner_needs_no_key(self):
        # первый пользователь — владелец программы, подписка ему не нужна
        self.assertIn("Лицензия не требуется", self.page)
        self.assertIn("вы владелец программы", self.page)

    def test_machine_id_shown(self):
        self.assertIn(appmod.machine_id(), self.page)


if __name__ == "__main__":
    unittest.main()
