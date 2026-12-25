"""3.30: публичные ссылки, фирменный стиль и форматы ИИ-агента, черновик КП по заявке."""
import io
import json
import os
import shutil
import unittest
from datetime import date, timedelta

import app as appmod


class LinksAgentQuoteTests(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("LICENSE_DISABLED", "PORTAL_LINK_DAYS")}
        os.environ["LICENSE_DISABLED"] = "1"
        os.environ.pop("PORTAL_LINK_DAYS", None)
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with appmod.app.app_context():
            appmod.db().execute("UPDATE users SET session_epoch=0 WHERE id=1"); appmod.db().commit()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0
        self.orders, self.clients = [], []

    def tearDown(self):
        with appmod.app.app_context():
            db = appmod.db()
            for oid in self.orders:
                o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
                if o:
                    try: shutil.rmtree(appmod.order_base(o), ignore_errors=True)
                    except Exception: pass
                    for t in ("files", "file_versions", "quote_items", "payments", "online_payments", "audit",
                              "share_access", "agent_runs", "tasks"):
                        try: db.execute(f"DELETE FROM {t} WHERE order_id=?", (oid,))
                        except Exception: pass
                    db.execute("DELETE FROM orders WHERE id=?", (oid,))
            for cid in self.clients:
                db.execute("DELETE FROM share_access WHERE token IN (SELECT portal_token FROM clients WHERE id=?)", (cid,))
                db.execute("DELETE FROM clients WHERE id=?", (cid,))
            for k in ("agent_colors", "agent_font", "agent_rules", "agent_brand", "agent_brief"):
                db.execute("DELETE FROM kv WHERE key=?", (k,))
            db.commit()
        for k, v in self._env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v

    def _order(self, title="Ссылки", **kw):
        with appmod.app.app_context():
            now = appmod.iso_now()
            f = {"title": title, "status": "Новый", "folder": "", "created": appmod.now(),
                 "created_iso": now, "updated_at": now}
            f.update(kw)
            cur = appmod.db().execute(f"INSERT INTO orders({', '.join(f)}) VALUES({', '.join('?' for _ in f)})",
                                      list(f.values()))
            appmod.db().commit()
            oid = cur.lastrowid
        self.orders.append(oid)
        return oid

    def _client(self, name="Клиент ссылок"):
        with appmod.app.app_context():
            cid = appmod.db().execute("INSERT INTO clients(name,created) VALUES(?,?)",
                                      (name, appmod.now())).lastrowid
            appmod.db().commit()
        self.clients.append(cid)
        return cid

    # --- публичные ссылки ---
    def test_links_page_revoke_rotate_and_access_log(self):
        cid = self._client()
        oid = self._order("Заказ со ссылками", client_id=cid, client="Клиент ссылок")
        with appmod.app.app_context():
            o = appmod.get_order(oid)
            share = appmod.ensure_share_token(oid)
            pay = appmod.ensure_pay_token(o, refresh=True)
            portal = appmod.ensure_portal_token(cid)
        # открытия попадают в журнал
        self.assertEqual(self.client.get(f"/pay/{pay}").status_code, 200)
        self.assertEqual(self.client.get(f"/c/{portal}").status_code, 200)
        with appmod.app.app_context():
            acts = {r["action"] for r in appmod.db().execute(
                "SELECT action FROM share_access WHERE token IN (?,?)", (pay, portal)).fetchall()}
            self.assertIn("pay_open", acts)
            self.assertIn("portal_open", acts)
        html = self.client.get("/links").get_data(as_text=True)
        self.assertIn("Публичные ссылки", html)
        self.assertIn("Заказ со ссылками", html)
        self.assertIn("открыта страница оплаты", html)
        self.assertIn("открыт личный кабинет", html)
        self.assertIn("Новый токен", html)
        # отключаем и включаем ссылку заказа
        self.client.post(f"/order/{oid}/share/action", data={"action": "revoke"})
        with appmod.app.app_context():
            self.assertEqual(appmod.share_state(appmod.get_order(oid)), "revoked")
        r = self.client.get(f"/s/{share}")
        self.assertIn("Ссылка отключена", r.get_data(as_text=True))
        self.client.post(f"/order/{oid}/share/action", data={"action": "extend"})
        with appmod.app.app_context():
            o = appmod.get_order(oid)
            self.assertEqual(appmod.share_state(o), "ok")
            self.assertEqual(o["share_expires"], (date.today() + timedelta(days=30)).isoformat())
        # новая ссылка заказа ломает старую
        self.client.post(f"/order/{oid}/share/action", data={"action": "rotate"})
        with appmod.app.app_context():
            new_share = appmod.get_order(oid)["share_token"]
        self.assertNotEqual(new_share, share)
        self.assertEqual(self.client.get(f"/s/{share}").status_code, 404)
        self.assertEqual(self.client.get(f"/s/{new_share}").status_code, 200)
        # кабинет: ротация и отключение
        self.client.post(f"/links/portal/{cid}", data={"action": "rotate"})
        with appmod.app.app_context():
            c = appmod.get_client(cid)
            self.assertNotEqual(c["portal_token"], portal)
            new_portal = c["portal_token"]
        self.assertEqual(self.client.get(f"/c/{portal}").status_code, 404)
        self.client.post(f"/links/portal/{cid}", data={"action": "revoke"})
        self.assertEqual(self.client.get(f"/c/{new_portal}").status_code, 404)

    def test_portal_link_expires(self):
        cid = self._client("Клиент срока")
        with appmod.app.app_context():
            portal = appmod.ensure_portal_token(cid)
            old = (date.today() - timedelta(days=400)).strftime("%Y-%m-%d %H:%M:%S")
            appmod.db().execute("UPDATE clients SET portal_token_at=? WHERE id=?", (old, cid)); appmod.db().commit()
        r = self.client.get(f"/c/{portal}")
        self.assertIn("Ссылка устарела", r.get_data(as_text=True))
        os.environ["PORTAL_LINK_DAYS"] = "500"
        self.assertEqual(self.client.get(f"/c/{portal}").status_code, 200)

    # --- ИИ-агент: фирменный стиль и форматы ---
    def test_brand_kit_and_batch_formats(self):
        self.assertEqual(appmod.normalize_colors("#0F766E, 123456, мусор, #0f766e"), "#0f766e,#123456")
        with appmod.app.app_context():
            appmod.kv_set("agent_colors", "#0f766e,#f59e0b")
            appmod.kv_set("agent_font", "serif")
            appmod.kv_set("agent_rules", "Логотип всегда внизу")
            cf = appmod.agent_cfg()
            txt = appmod.agent_brand_prompt(cf)
            self.assertIn("#0f766e", txt)
            self.assertIn("антиква", txt)
            self.assertIn("Логотип всегда внизу", txt)
        oid = self._order("Макет с фирстилем")
        from PIL import Image
        with appmod.app.app_context():
            o = appmod.get_order(oid)
            appmod.init_order_folder(oid, o["title"])
            o = appmod.get_order(oid)
            src = appmod.kind_dir(o, "source") / "фото.jpg"
            Image.new("RGB", (400, 300), "#334455").save(src, "JPEG")
            appmod.db().execute("INSERT INTO files(order_id,kind,name,size,uploaded) VALUES(?,?,?,?,?)",
                                (oid, "source", "фото.jpg", src.stat().st_size, appmod.now()))
            cur = appmod.db().execute("INSERT INTO agent_runs(order_id,created,status,step,note,who,opts) "
                                      "VALUES(?,?,?,?,?,?,?)",
                                      (oid, appmod.iso_now(), "queued", "В очереди", "", "тест",
                                       json.dumps({"use_results": False, "use_materials": False,
                                                   "formats": ["square", "story"]})))
            appmod.db().commit()
            run_id = cur.lastrowid
            calls = []

            def fake_claude(system, content, tool=None, max_tokens=4096, timeout=240):
                calls.append(content[0]["text"])
                spec = {"comment": "Готово",
                        "pages": [{"background": "#ffffff", "elements": [
                            {"type": "rect", "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.3, "fill": "#0f766e"},
                            {"type": "text", "x": 0.1, "y": 0.5, "w": 0.8, "h": 0.2, "text": "Заголовок",
                             "size": 0.06, "color": "#111111"}]}]}
                return spec, (100, 50)

            old = appmod.claude_call
            appmod.claude_call = fake_claude
            try:
                appmod.agent_worker(run_id)
            finally:
                appmod.claude_call = old
            self.assertEqual(len(calls), 2, "должно быть по запросу на каждый формат")
            self.assertTrue(any("Формат: Квадрат 1:1" in c for c in calls))
            self.assertTrue(any("Формат: Сторис 9:16" in c for c in calls))
            self.assertTrue(all("ФИРМЕННЫЕ ЦВЕТА" in c and "Логотип всегда внизу" in c for c in calls))
            run = appmod.db().execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            self.assertEqual(run["status"], "done", run["error"])
            ids = json.loads(run["outputs"])
            self.assertEqual(len(ids), 2)
            names = [r["name"] for r in appmod.db().execute(
                "SELECT name FROM files WHERE order_id=? AND kind='portfolio'", (oid,)).fetchall()]
            self.assertTrue(any("_square_" in n for n in names), names)
            self.assertTrue(any("_story_" in n for n in names), names)
            spec = json.loads(run["spec"])
            self.assertEqual(len(spec["sets"]), 2)
            self.assertEqual(run["tokens_in"], 200)
            # на странице заказа есть выбор форматов
            html = self.client.get(f"/order/{oid}").get_data(as_text=True)
            if "ИИ-агент" in html:
                self.assertIn('value="story"', html)

    # --- черновик КП по заявке ---
    def test_quote_draft_from_similar_order_and_services(self):
        old_oid = self._order("Визитки для кофейни", description="Нужны визитки и печать")
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("INSERT INTO quote_items(order_id,name,qty,price) VALUES(?,?,?,?)",
                       (old_oid, "Дизайн визитки", 1, 3000))
            db.commit()
            # цена услуги «Печать» для проверки совпадения по словам
            db.execute("UPDATE services SET price=500 WHERE name='Печать'"); db.commit()
        new_oid = self._order("Визитки для кофейни новые", description="Дизайн визитки и печать")
        html = self.client.get(f"/order/{new_oid}/quote").get_data(as_text=True)
        self.assertIn("Черновик КП по заявке", html)
        r = self.client.post(f"/order/{new_oid}/quote/from_brief", data={"ai": "1"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            items = appmod.db().execute("SELECT * FROM quote_items WHERE order_id=? ORDER BY id", (new_oid,)).fetchall()
            names = [i["name"] for i in items]
        self.assertIn("Дизайн визитки", names)
        self.assertIn("Печать", names)
        self.assertEqual([i["price"] for i in items if i["name"] == "Печать"][0], 500)
        # повторный запуск не дублирует позиции
        self.client.post(f"/order/{new_oid}/quote/from_brief", data={})
        with appmod.app.app_context():
            n = appmod.db().execute("SELECT COUNT(*) FROM quote_items WHERE order_id=?", (new_oid,)).fetchone()[0]
            self.assertEqual(n, len(names))
            # «заменить позиции» очищает прежние
        self.client.post(f"/order/{new_oid}/quote/from_brief", data={"replace": "1"})
        with appmod.app.app_context():
            n = appmod.db().execute("SELECT COUNT(*) FROM quote_items WHERE order_id=?", (new_oid,)).fetchone()[0]
            self.assertEqual(n, len(names))


if __name__ == "__main__":
    unittest.main()
