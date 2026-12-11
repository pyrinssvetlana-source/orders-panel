"""Копирует app.py во все папки обновлений, чтобы копии совпадали.

Запуск: python sync_copies.py
"""
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
COPIES = [
    "update/app.py",
    "updates/app.py",
    "dist/update/app.py",
    "dist/updates/app.py",
    "F:/0001144/OrdersPanel_portable/app.py",
]


def main():
    src = HERE / "app.py"
    if not src.is_file():
        print("нет файла app.py рядом со скриптом")
        return 1
    done, skipped = [], []
    for rel in COPIES:
        p = Path(rel)
        dst = p if p.is_absolute() else HERE / rel
        if not dst.parent.is_dir():
            skipped.append(str(dst))
            continue
        shutil.copy2(src, dst)
        done.append(str(dst))
    for p in done:
        print("скопировано:", p)
    for p in skipped:
        print("пропущено, нет папки:", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
