"""Доставка модулей обновлением: все orders_*.py из version.json скачиваются и проверяются."""
import base64
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import app as appmod


class UpdateFilesTests(unittest.TestCase):
    def setUp(self):
        self.priv = Ed25519PrivateKey.generate()
        self.old_pub = appmod.UPDATE_PUBLIC_KEY_B64
        appmod.UPDATE_PUBLIC_KEY_B64 = base64.b64encode(self.priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw)).decode("ascii")
        self.tmp = Path(tempfile.mkdtemp())
        self.created_tmp = []

    def tearDown(self):
        appmod.UPDATE_PUBLIC_KEY_B64 = self.old_pub
        for p in self.created_tmp:
            p.unlink(missing_ok=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_source(self, extra_files):
        app_src = 'APP_VERSION = "99.0.0"\nFlask(\n'
        (self.tmp / "app.py").write_bytes(app_src.encode("utf-8"))
        files = {}
        for name, content in extra_files.items():
            (self.tmp / name).write_bytes(content.encode("utf-8"))
            files[name] = hashlib.sha256((self.tmp / name).read_bytes()).hexdigest()
        meta = {"version": "99.0.0", "script": "app.py",
                "script_sha256": hashlib.sha256((self.tmp / "app.py").read_bytes()).hexdigest(),
                "files": files}
        raw = json.dumps(meta, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        meta["sig"] = appmod._b64url(self.priv.sign(raw))
        return meta

    def test_download_update_delivers_all_modules(self):
        files = {
            "orders_format.py": "def f():\n    return 1\n",
            "orders_backup.py": "def b():\n    return 2\n",
            "orders_templates.py": "PAGE = 'x'\n",
        }
        meta = self._make_source(files)
        info = {"loc": str(self.tmp / "version.json"), "m": meta, "version": "99.0.0", "newer": True}
        dest = appmod.download_update(info)
        self.created_tmp.append(dest)
        self.assertEqual(dest.name, "app.new.py")
        for name, content in files.items():
            p = appmod.UPDATE_TMP / name
            self.created_tmp.append(p)
            self.assertTrue(p.is_file(), name)
            self.assertEqual(p.read_text(encoding="utf-8"), content)

    def test_tampered_module_is_rejected(self):
        files = {"orders_format.py": "def f():\n    return 1\n"}
        meta = self._make_source(files)
        # подменяем модуль в источнике после подписи манифеста
        (self.tmp / "orders_format.py").write_bytes("вредоносный код\n".encode("utf-8"))
        info = {"loc": str(self.tmp / "version.json"), "m": meta, "version": "99.0.0", "newer": True}
        with self.assertRaises(ValueError):
            appmod.download_update(info)
        dest = appmod.UPDATE_TMP / "app.new.py"
        if dest.exists():
            self.created_tmp.append(dest)
        mod = appmod.UPDATE_TMP / "orders_format.py"
        self.assertFalse(mod.exists())

    def test_bad_extra_name_rejected(self):
        with self.assertRaises(ValueError):
            appmod.update_extra_files({"files": {"../app.py": "x"}})
        with self.assertRaises(ValueError):
            appmod.update_extra_files({"files": {"orders-format.py": "x"}})


if __name__ == "__main__":
    unittest.main()
