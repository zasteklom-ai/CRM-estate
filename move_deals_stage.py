# -*- coding: utf-8 -*-
"""Разовая массовая правка: перенос всех сделок из этапа «Новая заявка» в «Успешно».

Процедура — skills/db-change: бэкап сделан до запуска, скрипт поддерживает --dry-run,
каждая сделка логируется в activity (action="deal_stage_bulk"), печатается отчёт «до/после».

Запуск:
    python move_deals_stage.py --dry-run   # только показать, что изменится
    python move_deals_stage.py             # выполнить перенос
"""
import argparse
import json
import os
import sqlite3
import sys
import time

DB_PATH = os.environ.get("CRM_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "crm.sqlite3"))
FROM_STAGE = "Новая заявка"
TO_STAGE = "Успешно"


def now():
    return int(time.time())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="только отчёт, без изменений")
    args = ap.parse_args()

    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row

    src = c.execute("SELECT * FROM stages WHERE name=?", (FROM_STAGE,)).fetchone()
    dst = c.execute("SELECT * FROM stages WHERE name=?", (TO_STAGE,)).fetchone()
    if not src or not dst:
        print("этап не найден:", FROM_STAGE if not src else TO_STAGE)
        sys.exit(1)

    deals = c.execute("SELECT id, stage_id FROM deals WHERE stage_id=?", (src["id"],)).fetchall()
    before = c.execute(
        "SELECT s.name, COUNT(d.id) cnt FROM stages s LEFT JOIN deals d ON d.stage_id=s.id"
        " GROUP BY s.id ORDER BY s.sort").fetchall()

    print("база:", DB_PATH)
    print("до:", {r["name"]: r["cnt"] for r in before})
    print("к переносу: %d сделок (%s -> %s)" % (len(deals), FROM_STAGE, TO_STAGE))
    if args.dry_run:
        print("dry-run: изменений не внесено")
        return

    ts = now()
    with c:
        c.execute("UPDATE deals SET stage_id=?, updated=? WHERE stage_id=?", (dst["id"], ts, src["id"]))
        for d in deals:
            c.execute(
                "INSERT INTO activity(ts,user_id,action,entity,entity_id,data) VALUES(?,?,?,?,?,?)",
                (ts, None, "deal_stage_bulk", "deal", d["id"],
                 json.dumps({"from": src["id"], "to": dst["id"], "script": "move_deals_stage.py"},
                            ensure_ascii=False)))

    after = c.execute(
        "SELECT s.name, COUNT(d.id) cnt FROM stages s LEFT JOIN deals d ON d.stage_id=s.id"
        " GROUP BY s.id ORDER BY s.sort").fetchall()
    print("после:", {r["name"]: r["cnt"] for r in after})
    print("обновлено сделок: %d, записей в activity: %d" % (len(deals), len(deals)))


if __name__ == "__main__":
    main()
