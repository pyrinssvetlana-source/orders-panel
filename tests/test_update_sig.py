"""Проверка подписи version.json.

Подпись не обязательна, но если поле sig есть, неверная подпись
должна остановить обновление.
"""
import base64
import json
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import app as appmod


class UpdateSignatureTests(unittest.TestCase):
    def setUp(self):
        self.priv = Ed25519PrivateKey.generate()
        pub = self.priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        self.old_pub = appmod.LICENSE_PUBLIC_KEY_B64
        appmod.LICENSE_PUBLIC_KEY_B64 = base64.b64encode(pub).decode("ascii")

    def tearDown(self):
        appmod.LICENSE_PUBLIC_KEY_B64 = self.old_pub

    def _sign(self, meta):
        raw = json.dumps(meta, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
        return appmod._b64url(self.priv.sign(raw))

    def test_valid_signature(self):
        meta = {"version": "3.17.2", "script": "app.py"}
        meta["sig"] = self._sign(meta)
        self.assertTrue(appmod.verify_update_meta(meta))

    def test_tampered_meta_is_rejected(self):
        meta = {"version": "3.17.2", "script": "app.py"}
        meta["sig"] = self._sign(meta)
        meta["version"] = "9.9.9"
        with self.assertRaises(ValueError):
            appmod.verify_update_meta(meta)

    def test_no_signature_is_allowed_for_old_files(self):
        self.assertIsNone(appmod.verify_update_meta({"version": "3.17.2"}))


if __name__ == "__main__":
    unittest.main()
