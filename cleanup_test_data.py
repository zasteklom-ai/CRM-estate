#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Разовая очистка демо-данных CRM перед боевым использованием.

Удаляет: клиентов, сделки, сообщения, очередь отправки (outbox), звонки,
журнал activity, сессии, счётчики нумерации, тестовые источники ui_smoke
(code 'testui%') и всех пользователей, кроме владельца (login='admin',
запасной вариант — первый пользователь с role='owner').
Оставляет: штатные источники, этапы воронки, каталог предложений, настройки.
Имя оставшегося пользователя меняет на «Админ».

Запуск:
    python cleanup_test_data.py --dry-run    # показать, что будет удалено, без изменений
    python cleanup_test_data.py              # применить
    set CRM_DB=... && python cleanup_test_data.py   # для другой базы
"""
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("CRM_DB") or os.path.join(ROOT, "crm.sqlite3")

DATA_TABLES = ["outbox", "messages", "calls", "deals", "clients", "activity", "sessions"]
ADMIN_NAME = "Админ"


def counts(c):
    out = {}
    for t in DATA_TABLES + ["users", "counters", "sources", "stages", "offers"]:
        out[t] = c.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
    return out


def main():
    dry = "--dry-run" in sys.argv
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row
    admin = c.execute("SELECT * FROM users WHERE login='admin'").fetchone()
    if not admin:
        admin = c.execute("SELECT * FROM users WHERE role='owner' ORDER BY id LIMIT 1").fetchone()
    if not admin:
        print("ОТМЕНА: не найден пользователь admin/owner — без него доступ к CRM будет потерян.")
        sys.exit(1)
    print("База: %s" % DB_PATH)
    print("Остаётся: id=%s login=%s role=%s, имя -> «%s»"
          % (admin["id"], admin["login"], admin["role"], ADMIN_NAME))
    print("Было:  %s" % counts(c))
    if dry:
        print("dry-run: изменения НЕ применены.")
        c.close()
        return
    c.execute("BEGIN IMMEDIATE")
    for t in DATA_TABLES:
        c.execute("DELETE FROM " + t)
    c.execute("DELETE FROM sources WHERE code LIKE ?", ("testui%",))
    c.execute("DELETE FROM users WHERE id<>?", (admin["id"],))
    c.execute("UPDATE users SET name=? WHERE id=?", (ADMIN_NAME, admin["id"]))
    c.execute("DELETE FROM counters")
    c.commit()
    print("Стало: %s" % counts(c))
    c.close()


if __name__ == "__main__":
    main()
