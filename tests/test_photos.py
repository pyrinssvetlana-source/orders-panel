import io
import unittest

import app as appmod

NAMES = ("Тест битого фото", "Тест плохого фото")


class PhotoTests(unittest.TestCase):
    def setUp(self):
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
        with appmod.app.app_context():
            appmod.db().executemany("DELETE FROM clients WHERE name=?", [(n,) for n in NAMES])
            appmod.db().commit()

    def test_missing_photo_cleared(self):
        """Запись о фото без файла чистится при открытии списка клиентов."""
        with appmod.app.app_context():
            c = appmod.create_client(NAMES[0])
            appmod.db().execute("UPDATE clients SET photo='нет-файла.png' WHERE id=?", (c["id"],))
            appmod.db().commit()
        r = self.client.get("/clients")
        self.assertEqual(r.status_code, 200)
        with appmod.app.app_context():
            self.assertIsNone(appmod.get_client(c["id"])["photo"])

    def test_missing_photo_client_page(self):
        """Карточка клиента с битым фото открывается без ошибки."""
        with appmod.app.app_context():
            c = appmod.create_client(NAMES[0])
            appmod.db().execute("UPDATE clients SET photo='нет-файла.png' WHERE id=?", (c["id"],))
            appmod.db().commit()
        r = self.client.get(f"/client/{c['id']}")
        self.assertEqual(r.status_code, 200)

    def test_bad_upload_rejected(self):
        """Файл, который не является картинкой, не сохраняется как фото."""
        data = {"name": NAMES[1], "photo": (io.BytesIO(b"not an image"), "x.png")}
        r = self.client.post("/clients/add", data=data, content_type="multipart/form-data",
                             follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("не картинка", r.get_data(as_text=True))
        with appmod.app.app_context():
            row = appmod.db().execute("SELECT photo FROM clients WHERE name=?", (NAMES[1],)).fetchone()
        self.assertIsNotNone(row)
        self.assertIsNone(row["photo"])


if __name__ == "__main__":
    unittest.main()
