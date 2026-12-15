"""Общие функции форматирования и разбора сумм для OrdersPanel.

Вынесены из app.py в отдельный модуль: так код проще поддерживать,
а автообновление доставляет модуль вместе с app.py.
"""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def human(n):
    """Размер в байтах -> читаемая строка."""
    for u in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "Б" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} ТБ"


def fmt_time(sec):
    """Секунды -> ЧЧ:ММ:СС."""
    sec = int(sec or 0)
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def fmt_date(v):
    """Дата в едином виде ДД.ММ.ГГГГ. Принимает ISO (YYYY-MM-DD) и ДД.ММ.ГГГГ [ЧЧ:ММ]."""
    s = str(v or "").strip()
    if not s:
        return "—"
    try:
        return date.fromisoformat(s[:10]).strftime("%d.%m.%Y")
    except ValueError:
        pass
    for n, f in ((16, "%d.%m.%Y %H:%M"), (10, "%d.%m.%Y")):
        try:
            return datetime.strptime(s[:n], f).strftime("%d.%m.%Y")
        except ValueError:
            pass
    return s


def parse_money(v, default=0.0, lo=None):
    """Сумма из формы: допускает запятую и пробелы, округляет до копеек."""
    try:
        d = Decimal(str(v if v is not None else "").replace(",", ".").replace("\u00a0", "").replace(" ", ""))
    except (InvalidOperation, ValueError, TypeError):
        return default
    d = d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    x = float(d)
    return max(lo, x) if lo is not None else x
