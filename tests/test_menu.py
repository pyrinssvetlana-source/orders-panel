"""Проверки меню и навигации: группы, поиск, подсветка, счётчики, настройки,
мобильная панель, закрепление, кнопка «Создать», уведомления, клавиатура и компактный вид."""
import os
import re
import shutil
import unittest
from datetime import date, timedelta

import app as appmod


class MenuTests(unittest.TestCase):
    def setUp(self):
        self._ld = os.environ.get("LICENSE_DISABLED")
        os.environ["LICENSE_DISABLED"] = "1"
        appmod.app.config["TESTING"] = True
        appmod.init_db()
        self.client = appmod.app.test_client()
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("UPDATE users SET session_epoch=0, role='manager' WHERE id=1")
            db.commit()
        with self.client.session_transaction() as s:
            s["uid"] = 1
            s["epoch"] = 0
        self.created_orders = []

    def tearDown(self):
        with appmod.app.app_context():
            db = appmod.db()
            for oid in self.created_orders:
                o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
                if o:
                    try: shutil.rmtree(appmod.order_base(o), ignore_errors=True)
                    except Exception: pass
                    for tbl in ("files", "tasks", "payments", "quote_items", "order_costs", "audit",
                                "messages", "client_outbox", "notifications", "order_checklist", "quote_revisions"):
                        try: db.execute(f"DELETE FROM {tbl} WHERE order_id=?", (oid,))
                        except Exception: pass
                    db.execute("DELETE FROM orders WHERE id=?", (oid,))
            db.commit()
        if self._ld is None:
            os.environ.pop("LICENSE_DISABLED", None)
        else:
            os.environ["LICENSE_DISABLED"] = self._ld

    def _order(self, title="Меню-тест", **kw):
        with appmod.app.app_context():
            now = appmod.iso_now()
            fields = {"title": title, "status": "Новый", "folder": "", "created": appmod.now(),
                      "created_iso": now, "updated_at": now}
            fields.update(kw)
            cols = ", ".join(fields)
            marks = ", ".join("?" for _ in fields)
            cur = appmod.db().execute(f"INSERT INTO orders({cols}) VALUES({marks})", list(fields.values()))
            appmod.db().commit()
            oid = cur.lastrowid
        self.created_orders.append(oid)
        return oid

    def _row(self, html, key):
        m = re.search(r'<div class="d-row" data-key="' + re.escape(key) + r'">(.*?)</div>', html, re.S)
        self.assertIsNotNone(m, f"нет пункта меню {key}")
        return m.group(1)

    def test_1_groups_and_drawer_search(self):
        html = self.client.get("/").get_data(as_text=True)
        for title in ("Работа", "Клиенты", "Деньги и отчёты", "Работа и контент", "Администрирование"):
            self.assertIn(title, html)
        self.assertIn('id="dsearch"', html)
        self.assertIn('id="searchbtn"', html)
        self.assertIn('class="d-pin"', html)
        # рисованные SVG-иконки вместо эмодзи
        self.assertIn('class="ic-sprite"', html)
        self.assertGreaterEqual(html.count('<symbol id="i-'), 26)
        self.assertIn('<use href="#i-index"></use>', html)
        self.assertIn('<use href="#i-settings"></use>', html)
        self.assertNotIn('>📋<', html)
        self.assertNotIn('>⚙<', html)
        css = self.client.get("/static/app.css").get_data(as_text=True)
        self.assertIn(".ic{width:22px;height:22px", css)
        self.assertIn(".d-ic .ic{width:21px;height:21px}", css)
        self.assertIn('href="/static/app.css?v=', html)

    def test_2_search_api_finds_sections_and_settings(self):
        items = self.client.get("/api/search?q=Отчёты").get_json()["items"]
        self.assertTrue(any(i["url"] == "/reports" and i["hint"] == "раздел" for i in items), items)
        items = self.client.get("/api/search?q=снимки").get_json()["items"]
        self.assertTrue(any(i["url"] == "/backups" for i in items), items)
        items = self.client.get("/api/search?q=реквизиты").get_json()["items"]
        self.assertTrue(any(i["url"] == "/settings/docs" for i in items), items)

    def test_3_active_highlight_and_crumbs(self):
        html = self.client.get("/settings/general").get_data(as_text=True)
        row = self._row(html, "settings_page")
        self.assertIn('class="cur"', row)
        self.assertIn('aria-current="page"', row)
        self.assertIn('href="/settings">Настройки</a>', html)
        self.assertIn("Общие настройки", html)
        oid = self._order("Меню-активный")
        html = self.client.get(f"/order/{oid}").get_data(as_text=True)
        self.assertIn('class="cur"', self._row(html, "index"))
        html = self.client.get("/clients?regular=1").get_data(as_text=True)
        self.assertIn('class="cur"', self._row(html, "clients_regular"))

    def test_4_counters_in_menu(self):
        oid = self._order("Меню-долг", deadline="2020-01-01", amount=5000)
        with appmod.app.app_context():
            db = appmod.db()
            db.execute("INSERT INTO tasks(order_id,title,due,status,created) VALUES(?,?,?,'Новая',?)",
                       (oid, "Срочная задача", date.today().isoformat(), appmod.iso_now()))
            db.execute("INSERT INTO tasks(order_id,title,due,status,created) VALUES(?,?,?,'Новая',?)",
                       (oid, "Задача на потом", (date.today() + timedelta(days=5)).isoformat(), appmod.iso_now()))
            db.commit()
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn("badge warn", self._row(html, "today_page"))
        tasks_row = self._row(html, "tasks_page")
        self.assertIn("badge warn", tasks_row)
        self.assertIn(">1<", tasks_row)                                     # только срочная задача
        debt_row = self._row(html, "documents_page")
        self.assertIn("badge warn", debt_row)
        self.assertIn("Должников:", debt_row)
        backups_row = self._row(html, "backups_page")
        self.assertIn("Снимок давно не делался", backups_row)

    def test_5_settings_status_panel_and_search(self):
        html = self.client.get("/settings").get_data(as_text=True)
        for frag in ("Поиск по настройкам", "Реквизиты и шаблоны документов", "Меню и навигация",
                     'id="setcompact"', 'id="setslots"', "Снимков пока нет"):
            self.assertIn(frag, html)
        self.assertRegex(html, r'class="setstat (ok|warn|mute)">(Telegram|Почта|Вебхук|Реквизиты)')

    def test_6_mobile_nav_config_and_autoclose(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="mnav"', html)
        self.assertIn('src="/static/app.js?v=', html)
        js = self.client.get("/static/app.js").get_data(as_text=True)
        self.assertIn("mnav_slots", js)
        self.assertIn("innerWidth<=860", js)
        s = self.client.get("/settings").get_data(as_text=True)
        self.assertIn("Кнопки внизу на телефоне", s)
        self.assertIn("mnav_slots", s)

    def test_7_pins_recent_and_12_compact_mode(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="dquick"', html)
        js = self.client.get("/static/app.js").get_data(as_text=True)
        self.assertIn("menu_pins", js)
        self.assertIn("menu_recent", js)
        self.assertIn('id="compactchk"', html)
        self.assertIn("menu_compact", js)
        css = self.client.get("/static/app.css").get_data(as_text=True)
        self.assertIn(".drawer.compact .g-full", css)
        self.assertIn('class="g-compact">Ещё', html)

    def test_8_create_menu_and_10_no_duplicates(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="crtbtn"', html)
        for frag in ("/?new=1", "/clients#newclient", "/tasks?new=1", "/services", "/templates"):
            self.assertIn(frag, html)
        self.assertNotIn('id="pfpanel"', html)
        self.assertIn('class="pfbtn pflink"', html)
        self.assertNotIn('data-key="notifications_page"', html)
        self.assertIn('title="Уведомления"', html)

    def test_9_notif_status_and_11_keyboard(self):
        html = self.client.get("/").get_data(as_text=True)
        for frag in ('id="notifbtn"', 'id="notifstate"'):
            self.assertIn(frag, html)
        js = self.client.get("/static/app.js").get_data(as_text=True)
        for frag in ("запрещены в браузере", "ArrowDown", "e.key==='m'", "focusables", "e.key==='Tab'"):
            self.assertIn(frag, js)

    def test_quick_task_from_menu(self):
        oid = self._order("Задача из шапки")
        html = self.client.get("/tasks?new=1").get_data(as_text=True)
        self.assertIn("Новая задача", html)
        self.assertIn('action="/task/new"', html)
        r = self.client.post("/task/new", data={"order_id": str(oid), "title": "Проверка задачи",
                                                "due": "2020-01-02"})
        self.assertEqual(r.status_code, 302)
        with appmod.app.app_context():
            row = appmod.db().execute("SELECT * FROM tasks WHERE order_id=? AND title=?",
                                      (oid, "Проверка задачи")).fetchone()
        self.assertIsNotNone(row)


if __name__ == "__main__":
    unittest.main()
