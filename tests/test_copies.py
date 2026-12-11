import hashlib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COPIES = ["update/app.py", "updates/app.py", "dist/update/app.py", "dist/updates/app.py"]


def md5(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


class CopiesTests(unittest.TestCase):
    def test_copies_match(self):
        src = md5(ROOT / "app.py")
        for rel in COPIES:
            p = ROOT / rel
            if not p.exists():
                continue
            self.assertEqual(md5(p), src, f"{rel} отличается от app.py — запустите python sync_copies.py")


if __name__ == "__main__":
    unittest.main()
