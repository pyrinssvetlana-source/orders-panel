"""Система лицензий: проверка ключей, активация, восстановление."""
import base64
import json
import sys
import unittest

import app as appmod


class LicenseTests(unittest.TestCase):
    def setUp(self):
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self._backup_external()
        self._clear_external()
        with appmod.app.app_context():
            appmod.db().execute("DELETE FROM license_state")
            appmod.db().commit()

    def tearDown(self):
        self._restore_external()
        with appmod.app.app_context():
            appmod.db().execute("DELETE FROM license_state")
            appmod.db().commit()

    # ---------- helpers ----------
    def _backup_external(self):
        self._file_backup = {}
        for p in appmod._license_external_paths():
            self._file_backup[p] = p.read_text(encoding="utf-8") if p.is_file() else None
        self._reg_backup = None
        self._reg_existed = False
        if sys.platform == "win32":
            try:
                import winreg
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\OrdersPanel", 0, winreg.KEY_READ)
                self._reg_backup = winreg.QueryValueEx(key, "license")[0]
                self._reg_existed = True
                winreg.CloseKey(key)
            except Exception:
                self._reg_backup = None
                self._reg_existed = False

    def _clear_external(self):
        for p in appmod._license_external_paths():
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
        if sys.platform == "win32":
            try:
                import winreg
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\OrdersPanel", 0, winreg.KEY_WRITE)
                winreg.DeleteValue(key, "license")
                winreg.CloseKey(key)
            except Exception:
                pass

    def _restore_external(self):
        for p, content in self._file_backup.items():
            try:
                if content is None:
                    p.unlink(missing_ok=True)
                else:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(content, encoding="utf-8")
            except Exception:
                pass
        if sys.platform == "win32":
            try:
                import winreg
                key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\OrdersPanel")
                if self._reg_existed:
                    winreg.SetValueEx(key, "license", 0, winreg.REG_SZ, self._reg_backup)
                else:
                    try:
                        winreg.DeleteValue(key, "license")
                    except FileNotFoundError:
                        pass
                winreg.CloseKey(key)
            except Exception:
                pass

    def _make_key(self, machine, expiry="2099-12-31"):
        from cryptography.hazmat.primitives.asymmetric import ed25519
        priv = ed25519.Ed25519PrivateKey.generate()
        from cryptography.hazmat.primitives import serialization
        pub_raw = priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        old_pub = appmod.LICENSE_PUBLIC_KEY_B64
        appmod.LICENSE_PUBLIC_KEY_B64 = base64.b64encode(pub_raw).decode("ascii")
        payload = {
            "v": 2,
            "expiry": expiry,
            "machine": machine,
            "issued": "2026-01-01T00:00:00",
            "days": 30,
        }
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        sig = priv.sign(raw)
        key = "OPS2-" + appmod._b64url(raw) + "." + appmod._b64url(sig)
        return key, old_pub

    # ---------- tests ----------
    def test_rejects_invalid_formats(self):
        mid = appmod.machine_id()
        for key in ("", "OPS1-abc.def", "OPS2-abc", "OPS2-a.b", "OPS2-@@@.@@@"):
            ok, _ = appmod.verify_license_key(key, mid)
            self.assertFalse(ok, key)

    def test_rejects_wrong_machine(self):
        mid = appmod.machine_id()
        key, old_pub = self._make_key("some-other-machine")
        try:
            ok, msg = appmod.verify_license_key(key, mid)
            self.assertFalse(ok)
            self.assertIn("другой машины", msg)
        finally:
            appmod.LICENSE_PUBLIC_KEY_B64 = old_pub

    def test_rejects_expired(self):
        mid = appmod.machine_id()
        key, old_pub = self._make_key(mid, expiry="2000-01-01")
        try:
            ok, msg = appmod.verify_license_key(key, mid)
            self.assertFalse(ok)
            self.assertIn("срок", msg.lower())
        finally:
            appmod.LICENSE_PUBLIC_KEY_B64 = old_pub

    def test_accepts_valid_key(self):
        mid = appmod.machine_id()
        key, old_pub = self._make_key(mid)
        try:
            ok, res = appmod.verify_license_key(key, mid)
            self.assertTrue(ok)
            self.assertEqual(res["machine"], mid)
            self.assertEqual(res["expiry"], "2099-12-31")
        finally:
            appmod.LICENSE_PUBLIC_KEY_B64 = old_pub

    def test_activate_and_status(self):
        mid = appmod.machine_id()
        key, old_pub = self._make_key(mid)
        try:
            with appmod.app.app_context():
                ok, res = appmod.activate_license(key)
                self.assertTrue(ok)
                st, info = appmod.license_status()
                self.assertEqual(st, "licensed")
                self.assertEqual(info["until"], "2099-12-31")
        finally:
            appmod.LICENSE_PUBLIC_KEY_B64 = old_pub

    def test_recovery_after_db_loss(self):
        mid = appmod.machine_id()
        key, old_pub = self._make_key(mid)
        try:
            with appmod.app.app_context():
                ok, _ = appmod.activate_license(key)
                self.assertTrue(ok)
                # удаляем состояние из БД
                appmod.db().execute("DELETE FROM license_state")
                appmod.db().commit()
                st, info = appmod.license_status()
                self.assertEqual(st, "licensed")
                self.assertEqual(info["until"], "2099-12-31")
        finally:
            appmod.LICENSE_PUBLIC_KEY_B64 = old_pub

    def test_owner_needs_no_subscription(self):
        with appmod.app.app_context():
            appmod.db().execute(
                "INSERT OR REPLACE INTO license_state(id, trial_started_at, trial_days, machine_id, last_seen) VALUES(1,?,?,?,?)",
                ("2000-01-01 00:00:00", 14, appmod.machine_id(), appmod.iso_now()))
            appmod.db().commit()
            st, _ = appmod.license_status()
            self.assertEqual(st, "expired")
            # владелец программы — первый пользователь; ключ не нужен
            appmod.g.user = {"id": 1, "role": "owner"}
            st, info = appmod.license_status()
            self.assertEqual(st, "licensed")
            self.assertEqual(info.get("reason"), "owner")
            # второй пользователь без ключа остаётся без подписки
            appmod.g.user = {"id": 2, "role": "manager"}
            st, _ = appmod.license_status()
            self.assertEqual(st, "expired")

    def test_forged_licensed_until_without_valid_key(self):
        with appmod.app.app_context():
            appmod.db().execute(
                "INSERT OR REPLACE INTO license_state(id, trial_started_at, trial_days, licensed_until, license_key, machine_id, last_seen) "
                "VALUES(1,?,?,?,?,?,?)",
                ("2000-01-01 00:00:00", 14, "2099-12-31 00:00:00", "OPS2-forged.key",
                 appmod.machine_id(), appmod.iso_now()))
            appmod.db().commit()
            appmod._license_cache_clear()
            st, info = appmod.license_status()
            self.assertNotEqual(st, "licensed")

    def test_trial_status(self):
        with appmod.app.app_context():
            st, info = appmod.license_status()
            self.assertIn(st, ("trial", "licensed", "expired"))
            if st == "trial":
                self.assertGreaterEqual(info.get("left", 0), 0)


if __name__ == "__main__":
    unittest.main()
