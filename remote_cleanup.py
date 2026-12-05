#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Разовая очистка удалённой CRM через её HTTP API (без SSH).
Снимает JSON-слепок данных в файл, затем удаляет сделки, клиентов,
пользователей (кроме владельца), тестовые источники testui*;
переименовывает владельца в «Админ». Запуск: python remote_cleanup.py"""
import json
import time
import urllib.request

BASE = "http://185.20.227.183:8080"
SNAPSHOT = "crm-remote-backup-%s.json" % time.strftime("%Y%m%d-%H%M%S")


def api(method, path, token=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Session-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def main():
    st, login = api("POST", "/api/login", body={"login": "admin", "password": "admin123"})
    if st != 200:
        raise SystemExit("вход не удался: %s %s" % (st, login))
    tok = login["token"]
    print("вход: OK, пользователь: %s (%s)" % (login["user"]["name"], login["user"]["login"]))

    snap = {}
    for name, path in [("deals", "/api/deals"), ("clients", "/api/clients"),
                       ("calls", "/api/calls"), ("users", "/api/admin/users"),
                       ("sources", "/api/admin/sources")]:
        st, snap[name] = api("GET", path, tok)
        if st != 200:
            raise SystemExit("слепок %s не удался: %s" % (name, st))
    with open(SNAPSHOT, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
    deals = snap["deals"]["deals"]
    clients = snap["clients"]["clients"]
    users = snap["users"]["users"]
    sources = snap["sources"]["sources"] if isinstance(snap["sources"], dict) else snap["sources"]
    print("слепок -> %s: сделок %d, клиентов %d, пользователей %d, звонков %d, источников %d"
          % (SNAPSHOT, len(deals), len(clients), len(users), len(snap["calls"]["calls"]), len(sources)))

    for d in deals:
        st, r = api("DELETE", "/api/deals/%d" % d["id"], tok)
        if st != 200:
            print("!! сделка %d: %s %s" % (d["id"], st, r))
    print("сделки удалены: %d" % len(deals))

    for c in clients:
        st, r = api("DELETE", "/api/clients/%d" % c["id"], tok)
        if st != 200:
            print("!! клиент %d: %s %s" % (c["id"], st, r))
    print("клиенты удалены: %d" % len(clients))

    for u in users:
        if u["role"] == "owner" or u["login"] == "admin":
            continue
        st, r = api("DELETE", "/api/admin/users/%d" % u["id"], tok)
        print("пользователь %s: %s" % (u["login"], "удалён" if st == 200 else "%s %s" % (st, r)))

    for s in sources:
        if str(s.get("code", "")).startswith("testui"):
            st, r = api("DELETE", "/api/admin/sources/%d" % s["id"], tok)
            print("источник %s: %s" % (s["code"], "удалён" if st == 200 else "%s %s" % (st, r)))

    me = next(u for u in users if u["login"] == "admin")
    st, r = api("PATCH", "/api/admin/users/%d" % me["id"], tok, {"name": "Админ"})
    print("переименование admin -> «Админ»: %s" % ("OK" if st == 200 else "%s %s" % (st, r)))

    st, deals2 = api("GET", "/api/deals", tok)
    st, clients2 = api("GET", "/api/clients", tok)
    st, users2 = api("GET", "/api/admin/users", tok)
    print("ПОСЛЕ: сделок %d, клиентов %d, пользователей %s"
          % (len(deals2["deals"]), len(clients2["clients"]),
             [(u["login"], u["name"]) for u in users2["users"]]))
    for lg in ("olga", "marina", "igor"):
        st, _ = api("POST", "/api/login", body={"login": lg, "password": "demo123"})
        print("старый вход %s: HTTP %d" % (lg, st))


if __name__ == "__main__":
    main()
