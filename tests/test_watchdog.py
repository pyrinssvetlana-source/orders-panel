"""Сторож обновления: если новая версия не поднялась, он возвращает старый файл.

Проверяем на временных папках и копиях: настоящая программа не затрагивается.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import app as appmod

POWERSHELL = "powershell.exe"


@unittest.skipUnless(os.name == "nt" and Path("C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe").exists(),
                     "нужен Windows PowerShell")
class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="watchdog_"))
        self.script = self.tmp / "watchdog.ps1"
        self.script.write_text(appmod.WATCHDOG_PS1, encoding="utf-8-sig")
        self.target = self.tmp / "target.exe"
        self.old = self.tmp / "old.exe"
        self.target.write_bytes(b"broken new version")
        self.old.write_bytes(b"good old version")
        self.health = self.tmp / "health.json"

    def tearDown(self):
        for p in self.tmp.rglob("*"):
            try: p.unlink()
            except OSError: pass
        try: self.tmp.rmdir()
        except OSError: pass

    def _run(self, version, wait=2):
        return subprocess.run(
            [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.script),
             "-Target", str(self.target), "-Old", str(self.old), "-Health", str(self.health),
             "-Version", version, "-Wait", str(wait), "-NoStart"],
            capture_output=True, text=True, timeout=90)

    def test_rolls_back_when_new_version_silent(self):
        r = self._run("3.17.6")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(self.target.read_bytes(), b"good old version", "старый файл не вернулся")

    def test_keeps_new_version_when_health_ok(self):
        self.health.write_text(json.dumps({"version": "3.17.6"}), encoding="utf-8")
        r = self._run("3.17.6", wait=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.target.read_bytes(), b"broken new version", "сторож зря вернул старый файл")


if __name__ == "__main__":
    unittest.main()
