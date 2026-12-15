"""Копирует app.py и модули orders_*.py во все папки обновлений, чтобы копии совпадали.

Запуск: python sync_copies.py
"""
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
COPIES = [
    "update",
    "updates",
    "dist/update",
    "dist/updates",
    "F:/0001144/OrdersPanel_portable",
]


def main():
    src = HERE / "app.py"
    if not src.is_file():
        print("нет файла app.py рядом со скриптом")
        return 1
    files = [src] + sorted(p for p in HERE.glob("orders_*.py") if p.is_file())
    done, skipped = [], []
    for rel in COPIES:
        d = Path(rel)
        if not d.is_absolute():
            d = HERE / rel
        if not d.is_dir():
            skipped.append(str(d))
            continue
        # в портативную папку на F: кладём только app.py, остальные модули уже внутри exe
        targets = files if not rel.startswith("F:") else [src]
        for f in targets:
            shutil.copy2(f, d / f.name)
        done.append(str(d))
    for p in done:
        print("скопировано:", p)
    for p in skipped:
        print("пропущено, нет папки:", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
