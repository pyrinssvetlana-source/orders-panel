"""Обновления 3.30: подпись обязательна, канал stable/beta, что нового,
сквозная проверка установки обновления из исходников на временной копии."""
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import app as appmod

ROOT = Path(__file__).resolve().parent.parent


class UpdateV330Tests(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("UPDATE_CHANNEL", "UPDATE_SOURCE", "LICENSE_DISABLED")}
        os.environ["LICENSE_DISABLED"] = "1"
        os.environ.pop("UPDATE_CHANNEL", None)
        os.environ.pop("UPDATE_SOURCE", None)
        self.tmp = Path(tempfile.mkdtemp())
        self.priv = Ed25519PrivateKey.generate()
        self.old_pub = appmod.UPDATE_PUBLIC_KEY_B64
        appmod.UPDATE_PUBLIC_KEY_B64 = base64.b64encode(self.priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)).decode("ascii")
        appmod.app.config["TESTING"] = True
        appmod.init_db()

    def tearDown(self):
        appmod.UPDATE_PUBLIC_KEY_B64 = self.old_pub
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _signed(self, meta):
        raw = json.dumps(meta, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        meta["sig"] = appmod._b64url(self.priv.sign(raw))
        return meta

    def _source_dir(self, channel, version="99.0.0"):
        src = 'APP_VERSION = "%s"\nFlask(\n' % version
        p = self.tmp / "app.py"
        p.write_bytes(src.encode("utf-8"))
        meta = {"version": version, "notes": "Новое в тесте", "script": "app.py", "channel": channel,
                "script_sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
        self._signed(meta)
        (self.tmp / "version.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return meta

    def test_beta_is_skipped_on_stable_channel(self):
        self._source_dir("beta")
        os.environ["UPDATE_CHANNEL"] = "stable"
        os.environ["UPDATE_SOURCE"] = str(self.tmp)
        info = appmod.check_update()
        self.assertTrue(appmod.vtuple(info["version"]) > appmod.vtuple(appmod.APP_VERSION))
        self.assertFalse(info["newer"])
        self.assertTrue(info["blocked_channel"])
        self.assertEqual(info["channel"], "beta")
        os.environ["UPDATE_CHANNEL"] = "beta"
        info = appmod.check_update()
        self.assertTrue(info["newer"])
        self.assertFalse(info["blocked_channel"])

    def test_stable_update_installs_on_any_channel(self):
        self._source_dir("stable")
        os.environ["UPDATE_CHANNEL"] = "beta"
        os.environ["UPDATE_SOURCE"] = str(self.tmp)
        info = appmod.check_update()
        self.assertTrue(info["newer"])
        self.assertFalse(info["blocked_channel"])

    def test_update_page_shows_channel_and_notes(self):
        old = appmod.LAST_UPDATE_FILE
        appmod.LAST_UPDATE_FILE = self.tmp / "last_update.json"
        try:
            appmod.save_update_notes({"version": "3.30.0", "notes": "Онлайн-оплата и ссылки"})
            self.assertEqual(appmod.last_update_info()["notes"], "Онлайн-оплата и ссылки")
            c = appmod.app.test_client()
            with c.session_transaction() as s:
                s["uid"] = 1
                s["epoch"] = 0
            html = c.get("/update").get_data(as_text=True)
            self.assertIn("Канал обновлений", html)
            self.assertIn("Онлайн-оплата и ссылки", html)
            r = c.post("/update/channel", data={"channel": "beta"})
            self.assertEqual(r.status_code, 302)
            self.assertEqual(appmod.update_channel(), "beta")
        finally:
            appmod.LAST_UPDATE_FILE = old

    def test_source_update_replaces_app_and_modules_with_backup(self):
        new_src = 'APP_VERSION = "99.0.0"\n# Flask( в комментарии\nFlask = object\n'
        upd = self.tmp / "upd"
        upd.mkdir()
        new_app = upd / "app.new.py"
        new_app.write_text(new_src, encoding="utf-8")
        mod_text = "def new_feature():\n    return 'ok'\n"
        (upd / "orders_format.py").write_text(mod_text, encoding="utf-8")
        meta = self._signed({
            "version": "99.0.0", "notes": "Тестовое обновление", "script": "app.py",
            "script_sha256": hashlib.sha256(new_app.read_bytes()).hexdigest(),
            "files": {"orders_format.py": hashlib.sha256((upd / "orders_format.py").read_bytes()).hexdigest()}})
        install = self.tmp / "install"
        install.mkdir()
        old_self = install / "app.py"
        old_self.write_text('APP_VERSION = "1.0.0"\n# Flask( в комментарии\nFlask = object\n', encoding="utf-8")
        (install / "orders_format.py").write_text("old = 1\n", encoding="utf-8")
        old = (appmod.FROZEN, appmod.SELF, appmod.UPDATE_TMP, appmod.LAST_UPDATE_FILE, appmod.PENDING_SETUP)
        appmod.FROZEN, appmod.SELF, appmod.UPDATE_TMP = False, old_self, upd
        appmod.LAST_UPDATE_FILE = self.tmp / "last_update.json"
        appmod.PENDING_SETUP = False
        try:
            with appmod.app.app_context():
                appmod.install_update(new_app, meta)
        finally:
            appmod.FROZEN, appmod.SELF, appmod.UPDATE_TMP, appmod.LAST_UPDATE_FILE, appmod.PENDING_SETUP = old
        self.assertEqual(old_self.read_text(encoding="utf-8"), new_src)
        self.assertEqual((install / "orders_format.py").read_text(encoding="utf-8"),
                         (upd / "orders_format.py").read_text(encoding="utf-8"))
        self.assertTrue(list(appmod.BACKUP_DIR.glob("*before-update*.zip")), "снимок перед обновлением не создан")

    def test_make_update_stops_without_signature(self):
        work = self.tmp / "mk"
        work.mkdir()
        shutil.copy2(ROOT / "make_update.py", work / "make_update.py")
        (work / "app.py").write_text('APP_VERSION = "3.30.0"\n', encoding="utf-8")
        (work / "orders_format.py").write_text("x = 1\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in ("ORDERS_PANEL_KEY_PASSWORD",)}
        r = subprocess.run([sys.executable, "make_update.py", "тест"], cwd=str(work), env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((work / "updates" / "version.json").exists())
        r = subprocess.run([sys.executable, "make_update.py", "тест", "--no-sign", "--channel=beta"],
                           cwd=str(work), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        meta = json.loads((work / "updates" / "version.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["channel"], "beta")
        self.assertNotIn("sig", meta)
        self.assertEqual(meta["notes"], "тест")


if __name__ == "__main__":
    unittest.main()
