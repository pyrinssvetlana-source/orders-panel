"""Проверка обязательной подписи version.json.

Без подписи или с неверной подписью обновление не принимается.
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
        self.old_pub = appmod.UPDATE_PUBLIC_KEY_B64
        appmod.UPDATE_PUBLIC_KEY_B64 = base64.b64encode(pub).decode("ascii")

    def tearDown(self):
        appmod.UPDATE_PUBLIC_KEY_B64 = self.old_pub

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

    def test_missing_signature_is_rejected(self):
        with self.assertRaises(ValueError):
            appmod.verify_update_meta({"version": "3.17.2"})

    def test_extra_files_manifest(self):
        meta = {"files": {"orders_format.py": "A" * 64}}
        self.assertEqual(appmod.update_extra_files(meta), {"orders_format.py": "a" * 64})
        with self.assertRaises(ValueError):
            appmod.update_extra_files({"files": {"../evil.py": "x"}})
        self.assertEqual(appmod.update_extra_files({}), {})


if __name__ == "__main__":
    unittest.main()
