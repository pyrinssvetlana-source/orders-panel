"""Дополнительные возможности OrdersPanel (3.25):
чек-лист готовности заказа, история и сравнение версий КП,
шаблоны договоров/актов/счетов, массовая печать, сводка.

Чистые функции без обращения к app.py: данные и функции форматирования
передаются аргументами.
"""

CHECKLIST_DEFAULT = [
    "ТЗ и пожелания клиента зафиксированы",
    "Материалы собраны",
    "Работа выполнена и проверена",
    "Клиент согласовал результат",
    "Оплата получена",
    "Файлы и исходники переданы",
]

TAG_LIMIT = 12
TAG_MAX_LEN = 24


def parse_tags(raw):
    """Строка тегов через запятую -> нормализованная строка без повторов."""
    seen, out = set(), []
    for part in (raw or "").replace(";", ",").replace("#", ",").split(","):
        t = " ".join(part.split()).strip().lower()[:TAG_MAX_LEN]
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t)
        if len(out) >= TAG_LIMIT:
            break
    return ",".join(out)


def tag_list(tags):
    return [t for t in (tags or "").split(",") if t]


def tag_chips_html(tags, url_for_tag, escape):
    """Ссылки-метки тегов для списка заказов."""
    out = []
    for t in tag_list(tags):
        href = url_for_tag(t)
        out.append(f"<a class='tagchip' href='{href}'>#{escape(t)}</a>")
    return "".join(out)


# ---------- версии КП и сравнение ----------

def quote_compare(old_items, new_items):
    """Сравнение позиций двух версий КП по названию.
    Возвращает список словарей: status, name, old_qty, old_price, new_qty, new_price.
    """
    def index(items):
        d = {}
        for it in items:
            key = str(it.get("name") or "").strip().lower()
            d[key] = it
        return d
    old, new = index(old_items), index(new_items)
    rows = []
    def num(v):
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0
    for key in sorted(set(old) | set(new)):
        a, b = old.get(key), new.get(key)
        if a and not b:
            rows.append({"status": "removed", "name": a.get("name", ""),
                         "old_qty": num(a.get("qty")), "old_price": num(a.get("price")),
                         "new_qty": None, "new_price": None})
        elif b and not a:
            rows.append({"status": "added", "name": b.get("name", ""),
                         "old_qty": None, "old_price": None,
                         "new_qty": num(b.get("qty")), "new_price": num(b.get("price"))})
        else:
            changed = abs(num(a.get("qty")) - num(b.get("qty"))) > 1e-9 or \
                      abs(num(a.get("price")) - num(b.get("price"))) > 0.004
            rows.append({"status": "changed" if changed else "same",
                         "name": b.get("name", ""),
                         "old_qty": num(a.get("qty")), "old_price": num(a.get("price")),
                         "new_qty": num(b.get("qty")), "new_price": num(b.get("price"))})
    order = {"added": 0, "removed": 1, "changed": 2, "same": 3}
    rows.sort(key=lambda r: (order.get(r["status"], 9), r["name"].lower()))
    return rows


# ---------- шаблоны документов ----------

DOC_TPL_LABELS = {
    "contract": "Договор",
    "act": "Акт выполненных работ",
    "invoice": "Счёт на оплату",
}

DOC_TPL_DEFAULTS = {
    "contract": (
        "ДОГОВОР № {number}\n"
        "г. ____________________                                {date}\n\n"
        "Исполнитель: {company}\n{requisites}\n\n"
        "Клиент (Заказчик): {client} {client_phone}\n\n"
        "1. ПРЕДМЕТ ДОГОВОРА\n"
        "Исполнитель выполняет работы по заказу №{order}: «{title}».\n"
        "Срок выполнения: {deadline}.\n"
        "Стоимость работ: {amount}.\n"
        "Условия оплаты: {terms}\n\n"
        "2. ПОРЯДОК СДАЧИ И ПРИЁМКИ\n"
        "Результат передаётся Заказчику в электронном виде. Заказчик проверяет\n"
        "результат и подтверждает приёмку. Замечания устраняются Исполнителем.\n\n"
        "3. ПРАВА И ОБЯЗАННОСТИ СТОРОН\n"
        "Исполнитель обязуется выполнить работу качественно и в срок.\n"
        "Заказчик обязуется принять результат и оплатить его.\n\n"
        "4. ПОДПИСИ СТОРОН\n"
        "Исполнитель: {sign}\n"
        "Заказчик: ____________________________ / {client}\n"
    ),
    "act": (
        "АКТ ВЫПОЛНЕННЫХ РАБОТ № {number}\n"
        "от {date}\n\n"
        "Исполнитель: {company}\n"
        "Заказчик: {client} {client_phone}\n"
        "Заказ №{order}: «{title}»\n\n"
        "Перечень выполненных работ:\n"
        "{items}\n\n"
        "Итого: {amount}\n"
        "Оплачено: {paid}\n"
        "Остаток: {debt}\n\n"
        "Работы выполнены в срок и в полном объёме. Заказчик претензий не имеет.\n\n"
        "Исполнитель: {sign}\n"
        "Заказчик: ____________________________ / {client}\n"
    ),
    "invoice": (
        "СЧЁТ НА ОПЛАТУ № {number}\n"
        "от {date}\n\n"
        "Поставщик: {company}\n{requisites}\n\n"
        "Покупатель: {client} {client_phone}\n"
        "Заказ №{order}: «{title}»\n\n"
        "{items}\n\n"
        "Итого к оплате: {amount}\n"
        "Условия оплаты: {terms}\n\n"
        "Подпись: {sign}\n"
    ),
}


def render_doc_template(template, values):
    """Подставляет значения {ключ} в шаблон. Неизвестные ключи остаются как есть."""
    out = template or ""
    for key, val in values.items():
        out = out.replace("{" + key + "}", str(val if val is not None else ""))
    return out


def render_items_text(items):
    """Позиции КП текстом для шаблонов документов. Принимает dict или sqlite3.Row."""
    def val(it, key):
        try: v = it[key]
        except (KeyError, IndexError, TypeError): return ""
        return v if v is not None else ""
    lines = []
    for i, it in enumerate(items, 1):
        qty = float(val(it, "qty") or 0)
        price = float(val(it, "price") or 0)
        lines.append(f"{i}. {val(it, 'name')} — {qty:g} × {price:.2f} = {qty * price:.2f}")
    return "\n".join(lines) if lines else "—"
