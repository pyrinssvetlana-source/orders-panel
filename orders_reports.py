"""Отчёт за период для OrdersPanel: сборка HTML-блока страницы «Отчёты».

Чистый модуль: получает соединение с базой, ставку часа, функцию денег,
ссылку на заказ и функцию экранирования из app.py.
"""
from datetime import date, timedelta


def build_reports_html(db, dfrom, dto, rate, money, order_url, escape):
    pay = db.execute("SELECT COALESCE(SUM(amount),0) s, COUNT(*) n FROM payments "
                     "WHERE date(created) BETWEEN date(?) AND date(?)", (dfrom, dto)).fetchone()
    new_orders = db.execute("SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM orders WHERE archived=0 "
                            "AND date(COALESCE(NULLIF(created_iso,''), updated_at)) BETWEEN date(?) AND date(?)",
                            (dfrom, dto)).fetchone()
    total_paid = float(pay["s"] or 0)
    period_sum = float(new_orders["s"] or 0)
    period_n = int(new_orders["n"] or 0)
    avg_check = period_sum / period_n if period_n else 0
    # долг и его возраст — одним запросом, без обхода заказов по одному
    debt_rows = db.execute(
        "SELECT o.id, o.title, o.deadline, o.created_iso, o.amount, COALESCE(p.s,0) paid FROM orders o "
        "LEFT JOIN (SELECT order_id, SUM(amount) s FROM payments GROUP BY order_id) p ON p.order_id=o.id "
        "WHERE o.archived=0 AND o.amount>COALESCE(p.s,0)").fetchall()
    debt = sum(float(r["amount"] or 0) - float(r["paid"] or 0) for r in debt_rows)
    buckets = [("0–30 дней", 0.0), ("31–60 дней", 0.0), ("61–90 дней", 0.0), ("больше 90", 0.0)]
    for r in debt_rows:
        base = (r["deadline"] or r["created_iso"] or "")[:10]
        try: age = max(0, (date.today() - date.fromisoformat(base)).days)
        except ValueError: age = 0
        idx = 0 if age <= 30 else 1 if age <= 60 else 2 if age <= 90 else 3
        buckets[idx] = (buckets[idx][0], buckets[idx][1] + float(r["amount"] or 0) - float(r["paid"] or 0))
    months = db.execute("SELECT substr(created,1,7) m, SUM(amount) s FROM payments "
                        "WHERE date(created) BETWEEN date(?) AND date(?) GROUP BY m ORDER BY m DESC",
                        (dfrom, dto)).fetchall()
    sources = db.execute("SELECT COALESCE(NULLIF(source,''),'Не указан') nm, COUNT(*) n FROM orders "
                         "WHERE archived=0 AND date(COALESCE(NULLIF(created_iso,''), updated_at)) BETWEEN date(?) AND date(?) "
                         "GROUP BY nm ORDER BY n DESC", (dfrom, dto)).fetchall()
    top = db.execute("SELECT COALESCE(c.name, NULLIF(o.client,''), 'Без клиента') nm, SUM(p.amount) s "
                     "FROM payments p JOIN orders o ON o.id=p.order_id LEFT JOIN clients c ON c.id=o.client_id "
                     "WHERE date(p.created) BETWEEN date(?) AND date(?) GROUP BY nm ORDER BY s DESC LIMIT 10",
                     (dfrom, dto)).fetchall()
    repeat_clients = db.execute("SELECT COUNT(*) FROM (SELECT client_id FROM orders WHERE client_id IS NOT NULL "
                                "AND archived=0 GROUP BY client_id HAVING COUNT(*)>=2)").fetchone()[0]
    clients_n = db.execute("SELECT COUNT(DISTINCT client_id) FROM orders WHERE client_id IS NOT NULL AND archived=0").fetchone()[0]
    cycle = db.execute("SELECT AVG(julianday(completed_at)-julianday(created_iso)) d FROM orders "
                       "WHERE completed_at IS NOT NULL AND date(completed_at) BETWEEN date(?) AND date(?)",
                       (dfrom, dto)).fetchone()[0]
    margin_rows = []
    if rate:
        agg = db.execute(
            "SELECT o.id, o.title, o.amount, COALESCE(t.sec,0) sec, COALESCE(c.s,0) extra "
            "FROM orders o LEFT JOIN (SELECT order_id, SUM(timer_seconds) sec FROM tasks GROUP BY order_id) t ON t.order_id=o.id "
            "LEFT JOIN (SELECT order_id, SUM(amount) s FROM order_costs GROUP BY order_id) c ON c.order_id=o.id "
            "WHERE o.archived=0 AND o.amount>0").fetchall()
        for r in agg:
            cost = float(r["sec"] or 0) / 3600 * rate + float(r["extra"] or 0)
            m = float(r["amount"] or 0) - cost
            if m < 0: margin_rows.append((r, cost, m))
        margin_rows.sort(key=lambda x: x[2])
    body = ("<form method='get' class='filters' style='margin-bottom:14px'>"
            f"<input type='date' name='from' value='{dfrom}' aria-label='С даты'>"
            f"<input type='date' name='to' value='{dto}' aria-label='По дату'>"
            "<button style='flex:none'>Показать</button>"
            "<a href='/reports' style='align-self:center'>весь год</a></form>"
            f"<p class='mute'>Период: {dfrom} — {dto}</p><div class='kpi'>"
            f"<div><span>Оплачено за период</span><b>{money(total_paid)}</b></div>"
            f"<div><span>Новых заказов</span><b>{period_n}</b></div>"
            f"<div><span>Сумма новых заказов</span><b>{money(period_sum)}</b></div>"
            f"<div><span>Средний чек</span><b>{money(avg_check)}</b></div>"
            f"<div><span>Долг сейчас</span><b style='color:{'var(--warn)' if debt > 0 else 'inherit'}'>{money(debt)}</b></div>"
            + (f"<div><span>Средний срок, дней</span><b>{float(cycle):.0f}</b></div>" if cycle else "")
            + "</div>"
            "<h2>Дебиторка по срокам</h2><table><tr><th>Возраст долга</th><th>Сумма</th></tr>"
            + "".join(f"<tr><td>{k}</td><td>{money(v)}</td></tr>" for k, v in buckets)
            + "</table>"
            "<h2>Поступления по месяцам</h2><table><tr><th>Месяц</th><th>Сумма</th><th>Динамика</th></tr>")
    max_month = max((float(m["s"] or 0) for m in months), default=0)
    body += "".join(
        f"<tr><td>{m['m']}</td><td>{money(m['s'])}</td>"
        f"<td style='width:45%'><div class='barrow'><i style='width:{max(2, float(m['s'] or 0) / max_month * 100) if max_month else 0:.0f}%'></i></div></td></tr>"
        for m in months) or \
        "<tr><td colspan='3' class='mute'>Поступлений нет</td></tr>"
    body += "</table><h2>Источники заказов за период</h2><table><tr><th>Источник</th><th>Заказов</th></tr>"
    body += "".join(f"<tr><td>{escape(s['nm'])}</td><td>{s['n']}</td></tr>" for s in sources)
    # воронка по статусам текущих заказов
    stages = ["Новый", "В работе", "На проверке", "Выполнен"]
    active = db.execute("SELECT status, COUNT(*) n FROM orders WHERE archived=0 GROUP BY status").fetchall()
    sc = {r["status"]: r["n"] for r in active}
    total_ord = sum(sc.values()) or 1
    body += "</table><h2>Воронка заказов</h2><table><tr><th>Статус</th><th>Заказов</th><th>Доля</th></tr>"
    for s_name in stages:
        n = sc.get(s_name, 0)
        pct = n * 100 / total_ord
        body += (f"<tr><td>{s_name}</td><td>{n}</td>"
                 f"<td style='width:50%'><div class='barrow'><i style='width:{max(2, pct) if n else 0:.0f}%'></i><b>{pct:.0f}%</b></div></td></tr>")
    body += "</table>"
    # сводка по сотрудникам за период
    staff = db.execute(
        "SELECT u.id, u.full_name, "
        "(SELECT COUNT(*) FROM orders o WHERE o.assignee_id=u.id AND o.archived=0) orders_now, "
        "(SELECT COUNT(*) FROM orders o WHERE o.assignee_id=u.id AND o.completed_at IS NOT NULL "
        " AND date(o.completed_at) BETWEEN date(?) AND date(?)) done_period, "
        "(SELECT COALESCE(SUM(o.amount),0) FROM orders o WHERE o.assignee_id=u.id AND o.completed_at IS NOT NULL "
        " AND date(o.completed_at) BETWEEN date(?) AND date(?)) revenue_period, "
        "(SELECT COUNT(*) FROM tasks t WHERE t.assignee_id=u.id AND t.status='Выполнена' "
        " AND date(COALESCE(t.updated,t.created)) BETWEEN date(?) AND date(?)) tasks_done, "
        "(SELECT COUNT(*) FROM tasks t JOIN orders o ON o.id=t.order_id WHERE t.assignee_id=u.id "
        " AND t.status NOT IN ('Выполнена','Отменена') AND o.archived=0) tasks_open, "
        "(SELECT COALESCE(SUM(t.timer_seconds),0) FROM tasks t WHERE t.assignee_id=u.id) sec, "
        "(SELECT COUNT(*) FROM orders o WHERE o.assignee_id=u.id AND o.archived=0 "
        " AND o.deadline IS NOT NULL AND o.deadline<>'' AND o.deadline<? AND o.status<>'Выполнен') overdue_now "
        "FROM users u WHERE u.role IN ('owner','manager','executor') ORDER BY u.full_name",
        (dfrom, dto, dfrom, dto, dfrom, dto, dto)).fetchall()
    body += "<h2>Отчёт по сотрудникам</h2>"
    if staff:
        max_sec = max((float(r["sec"] or 0) for r in staff), default=0)
        body += ("<div class='wrap'><table><tr><th>Сотрудник</th><th>Заказов в работе</th>"
                 "<th>Выполнено за период</th><th>Сумма выполненных</th><th>Задач выполнено</th>"
                 "<th>Открытых задач</th><th>Просрочено сейчас</th><th>Время (ч)</th><th>Нагрузка</th></tr>")
        for r in staff:
            sec = float(r["sec"] or 0)
            body += (f"<tr><td>{escape(r['full_name'] or '—')}</td><td>{r['orders_now']}</td>"
                     f"<td>{r['done_period']}</td><td>{money(r['revenue_period'])}</td>"
                     f"<td>{r['tasks_done']}</td><td>{r['tasks_open']}</td>"
                     f"<td style=\"color:{'var(--warn)' if r['overdue_now'] else 'inherit'}\">{r['overdue_now']}</td>"
                     f"<td>{sec / 3600:.1f}</td>"
                     f"<td style='width:18%'><div class='barrow'><i style='width:{max(2, sec / max_sec * 100) if max_sec else 0:.0f}%'></i></div></td></tr>")
        body += "</table></div>"
    else:
        body += "<p class='mute'>Сотрудников нет.</p>"
    body += ("<h2>Клиенты</h2><p>Повторных клиентов: <b>" + str(repeat_clients) + "</b> из " + str(clients_n) +
             f" · средний LTV: <b>{money(total_paid / clients_n if clients_n else 0)}</b></p>")
    body += "<h2>Топ клиентов по оплатам за период</h2><table><tr><th>Клиент</th><th>Оплачено</th></tr>"
    body += "".join(f"<tr><td>{escape(t['nm'])}</td><td>{money(t['s'])}</td></tr>" for t in top)
    body += "</table>"
    if margin_rows:
        body += "<h2>Убыточные заказы</h2><table><tr><th>№</th><th>Заказ</th><th>Сумма</th><th>Себестоимость</th><th>Маржа</th></tr>"
        for r, cost, m in margin_rows[:15]:
            body += (f"<tr><td><a href='{order_url(r['id'])}'>{r['id']}</a></td><td>{escape(r['title'])}</td>"
                     f"<td>{money(r['amount'])}</td><td>{money(cost)}</td><td style='color:var(--warn)'>{money(m)}</td></tr>")
        body += "</table>"
    body += ("<h2>Выгрузка</h2><p><a href='/export/xlsx/orders'>Заказы (XLSX)</a> · "
             "<a href='/export/xlsx/payments'>Платежи (XLSX)</a> · <a href='/export/xlsx/documents'>Реестр документов (XLSX)</a> · "
             "<a href='/export/orders.csv'>Заказы (CSV)</a> · <a href='/export/payments.csv'>Платежи (CSV)</a></p>"
             "<h2>Последние платежи</h2><table><tr><th>Когда</th><th>Заказ</th><th>Сумма</th><th>Примечание</th></tr>")
    for p in db.execute("SELECT p.*, o.title otitle FROM payments p JOIN orders o ON o.id=p.order_id ORDER BY p.id DESC LIMIT 15").fetchall():
        body += (f"<tr><td>{escape(p['created'] or '')}</td><td>№{p['order_id']} {escape(p['otitle'] or '')}</td>"
                 f"<td>{money(p['amount'])}</td><td>{escape(p['note'] or '')}</td></tr>")
    body += "</table>"
    return body

MONTHS_RU = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь")

def build_forecast_html(db, money, escape, today=None, rate=0):
    """Прогноз на текущий месяц: поступления, прибыль и загрузка по неделям."""
    today = today or date.today()
    mstart = today.replace(day=1)
    nstart = (mstart + timedelta(days=32)).replace(day=1)
    days_in_month = (nstart - mstart).days
    passed = (today - mstart).days + 1
    remaining = days_in_month - passed
    mtd = db.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date(created) BETWEEN date(?) AND date(?)",
                     (mstart.isoformat(), today.isoformat())).fetchone()[0] or 0
    avg_start = today - timedelta(days=89)
    avg90 = db.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE date(created) BETWEEN date(?) AND date(?)",
                       (avg_start.isoformat(), today.isoformat())).fetchone()[0] or 0
    daily_avg = float(avg90) / 90
    forecast_pay = float(mtd) + daily_avg * remaining
    # прибыль месяца: выполненные заказы минус себестоимость (время по ставке + расходы)
    done = db.execute(
        "SELECT o.amount, COALESCE(t.sec,0) sec, COALESCE(c.s,0) extra FROM orders o "
        "LEFT JOIN (SELECT order_id, SUM(timer_seconds) sec FROM tasks GROUP BY order_id) t ON t.order_id=o.id "
        "LEFT JOIN (SELECT order_id, SUM(amount) s FROM order_costs GROUP BY order_id) c ON c.order_id=o.id "
        "WHERE o.archived=0 AND o.completed_at IS NOT NULL AND date(o.completed_at) BETWEEN date(?) AND date(?)",
        (mstart.isoformat(), today.isoformat())).fetchall()
    rev_done, prof_done = 0.0, 0.0
    for r in done:
        a = float(r["amount"] or 0)
        cost = float(r["sec"] or 0) / 3600 * float(rate or 0) + float(r["extra"] or 0)
        rev_done += a; prof_done += a - cost
    prof_forecast = prof_done / passed * days_in_month if passed else 0.0
    body = (f"<h2>Прогноз на {MONTHS_RU[today.month - 1]} {today.year}</h2><div class='kpi'>"
            f"<div><span>Поступило с начала месяца</span><b>{money(mtd)}</b></div>"
            f"<div><span>Ожидается за месяц</span><b>{money(forecast_pay)}</b></div>"
            f"<div><span>Среднее поступление в день</span><b>{money(daily_avg)}</b></div>"
            f"<div><span>Прибыль с начала месяца</span><b>{money(prof_done)}</b></div>"
            f"<div><span>Прогноз прибыли за месяц</span><b>{money(prof_forecast)}</b></div></div>"
            "<p class='mute'>Поступления — по среднему за последние 90 дней. Прибыль — по выполненным заказам "
            "(сумма минус время по ставке часа и расходы). Это ориентир, а не гарантия.</p>")
    body += ("<h2>Загрузка по неделям</h2><table><tr><th>Неделя</th><th>Заказов к сдаче</th>"
             "<th>Сумма заказов</th><th>Задач к сроку</th></tr>")
    active = db.execute("SELECT id, deadline, amount FROM orders WHERE archived=0 AND status<>'Выполнен' "
                        "AND deadline IS NOT NULL AND deadline<>'' AND deadline>=? AND deadline<=?",
                        (today.isoformat(), (today + timedelta(days=27)).isoformat())).fetchall()
    tasks = db.execute("SELECT due FROM tasks WHERE status NOT IN ('Выполнена','Отменена') "
                       "AND due IS NOT NULL AND due<>'' AND due>=? AND due<=?",
                       (today.isoformat(), (today + timedelta(days=27)).isoformat())).fetchall()
    for w in range(4):
        ws = today + timedelta(days=w * 7)
        we = ws + timedelta(days=6)
        a, b = ws.isoformat(), we.isoformat()
        w_orders = [o for o in active if a <= o["deadline"] <= b]
        w_sum = sum(float(o["amount"] or 0) for o in w_orders)
        w_tasks = [t for t in tasks if a <= t["due"] <= b]
        label = f"{ws.strftime('%d.%m')}–{we.strftime('%d.%m')}"
        body += (f"<tr><td>{label}</td><td>{len(w_orders)}</td><td>{money(w_sum)}</td>"
                 f"<td>{len(w_tasks)}</td></tr>")
    body += "</table>"
    return body
