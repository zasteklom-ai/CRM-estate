#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Синхронизация сообщений Авито → CRM через официальный Messenger API (поллинг).

Цикл: OAuth2 client_credentials → GET /core/v1/accounts/self → список чатов
/messenger/v2 → новые сообщения /messenger/v3 (входящие гостей и исходящие
ответы менеджера из Авито; системные уведомления пропускаем) →
adapters.avito_message() → POST /webhook/chat. Дубликаты отсекает CRM по
provider_message_id; state-файл здесь лишь не даёт перечитывать и пересылать
уже обработанное.

Исходящие: CRM складывает ответы менеджеров в таблицу outbox (server.py),
этот процесс каждый цикл отправляет их через POST /messenger/v1 .../messages
и проставляет статус (pending/sent/failed) в outbox и messages.delivery.

Секреты — только из окружения, в код и settings не пишем:
  AVITO_CLIENT_ID, AVITO_CLIENT_SECRET  — приложение с developers.avito.ru
  CRM_WEBHOOK_TOKEN                     — Админка → Настройки (settings.webhook_token)
  CRM_BASE                              — по умолчанию http://127.0.0.1:8080
  CRM_DB                                — база CRM для outbox (по умолчанию ./crm.sqlite3)
  AVITO_SYNC_INTERVAL                   — пауза между циклами, сек (по умолчанию 60)
  AVITO_STATE                           — state-файл (по умолчанию integrations/.avito_sync_state.json)

Запуск:
  python integrations/avito_sync.py --once               # один проход по новым сообщениям
  python integrations/avito_sync.py --import-recent 24   # забрать сообщения за последние 24 часа
  python integrations/avito_sync.py                      # рабочий цикл с паузой

[FACT] endpoint'ы и grant_type=client_credentials — из документации developers.avito.ru;
       у сообщения есть direction («in»/«out») и type («text», «system», …) — системные
       уведомления Авито («цена снижена», «новая заявка») в CRM не передаём.
[CHECK] доступ к messenger-методам зависит от тарифа: чтение списка чатов работает,
        а чтение сообщений без подписки с API мессенджера отвечает HTTP 402
        («Перейдите на подписку с API мессенджера») — такие чаты пропускаем со сводкой.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import random
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adapters  # noqa: E402

API_BASE = "https://api.avito.ru"
TOKEN_URL = API_BASE + "/token"

CLIENT_ID = os.environ.get("AVITO_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("AVITO_CLIENT_SECRET", "")
INTERVAL = int(os.environ.get("AVITO_SYNC_INTERVAL", "60"))
STATE_PATH = os.environ.get("AVITO_STATE",
                            os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                         ".avito_sync_state.json"))

adapters.CRM_BASE = os.environ.get("CRM_BASE", adapters.CRM_BASE)
adapters.WEBHOOK_TOKEN = os.environ.get("CRM_WEBHOOK_TOKEN", adapters.WEBHOOK_TOKEN)

CRM_DB = os.environ.get("CRM_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                               "..", "crm.sqlite3"))
MAX_ATTEMPTS = 5  # попыток доставки исходящего, дальше — failed

_token = {"value": None, "exp": 0}


class ApiFail(Exception):
    """Ошибка вызова Авито после всех ретраев."""


class SubscriptionRequired(ApiFail):
    """HTTP 402: чтение сообщений чата требует подписки с API мессенджера."""


def log(msg):
    print("%s [avito] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


def http_json(req, tries=3):
    """GET/POST с ретраями 1/4/16 c + jitter на 429/5xx и сетевых сбоях. 4xx — сразу ApiFail."""
    delay = 1
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            body = e.read().decode()[:300]
            if e.code in (429, 500, 502, 503, 504) and attempt < tries - 1:
                time.sleep(delay + random.uniform(0, 1))
                delay *= 4
                continue
            raise ApiFail("HTTP %s от %s: %s" % (e.code, req.full_url, body))
        except (OSError, http.client.HTTPException) as e:
            # URLError/TimeoutError/ConnectionError — OSError; RemoteDisconnected — HTTPException
            if attempt < tries - 1:
                time.sleep(delay + random.uniform(0, 1))
                delay *= 4
                continue
            raise ApiFail("сеть: %s (%s)" % (e, req.full_url))


def get_token(force=False):
    """client_credentials → access_token; кэш с запасом 5 минут до истечения."""
    if not force and _token["value"] and time.time() < _token["exp"]:
        return _token["value"]
    body = urllib.parse.urlencode({"grant_type": "client_credentials",
                                   "client_id": CLIENT_ID,
                                   "client_secret": CLIENT_SECRET}).encode()
    req = urllib.request.Request(TOKEN_URL, data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        data = http_json(req, tries=2)
    except ApiFail as e:
        raise ApiFail("не удалось получить OAuth-токен (проверьте AVITO_CLIENT_ID/SECRET): %s" % e)
    _token["value"] = data["access_token"]
    _token["exp"] = time.time() + int(data.get("expires_in", 86400)) - 300
    log("OAuth-токен получен, живёт до %s" % time.strftime("%H:%M:%S", time.localtime(_token["exp"])))
    return _token["value"]


def api_get(path, params=None, retried401=False):
    url = API_BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + get_token()})
    try:
        return http_json(req)
    except ApiFail as e:
        if "HTTP 401" in str(e) and not retried401:
            get_token(force=True)
            return api_get(path, params, retried401=True)
        raise


def api_post(path, payload, retried401=False):
    req = urllib.request.Request(API_BASE + path, data=json.dumps(payload).encode(),
                                 headers={"Authorization": "Bearer " + get_token(),
                                          "Content-Type": "application/json"})
    try:
        return http_json(req)
    except ApiFail as e:
        if "HTTP 401" in str(e) and not retried401:
            get_token(force=True)
            return api_post(path, payload, retried401=True)
        raise


def send_chat_text(uid, chat_id, text):
    """Ответ гостю. [CHECK] схема тела — по доке: {"message": {"text": ...}, "type": "text"}."""
    return api_post("/messenger/v1/accounts/%s/chats/%s/messages" % (uid, chat_id),
                    {"message": {"text": text}, "type": "text"})


def flush_outbox(uid):
    """Доставка ответов менеджеров из CRM (таблица outbox) в чаты Авито.

    4xx (кроме 429) — окончательный failed: чат удалён, нет подписки и т.п.;
    5xx/сеть — pending, следующие попытки в следующих циклах (всего MAX_ATTEMPTS).
    """
    if not os.path.exists(CRM_DB):
        return 0
    db = sqlite3.connect(CRM_DB, timeout=20)
    db.row_factory = sqlite3.Row
    rows = db.execute("SELECT * FROM outbox WHERE status='pending' AND attempts<?"
                      " ORDER BY id LIMIT 20", (MAX_ATTEMPTS,)).fetchall()
    sent = 0
    for r in rows:
        try:
            res = send_chat_text(uid, r["chat_key"], r["text"])
        except ApiFail as e:
            permanent = any(c in str(e) for c in ("HTTP 400", "HTTP 402", "HTTP 403", "HTTP 404"))
            attempts = MAX_ATTEMPTS if permanent else r["attempts"] + 1
            status = "failed" if attempts >= MAX_ATTEMPTS else "pending"
            db.execute("UPDATE outbox SET attempts=?, status=?, last_error=? WHERE id=?",
                       (attempts, status, str(e)[:300], r["id"]))
            db.execute("UPDATE messages SET delivery=? WHERE id=?", (status, r["message_id"]))
            db.commit()
            log("outbox #%s → chat=%s: не доставлено (%s)%s"
                % (r["id"], r["chat_key"], str(e)[:120], " — окончательно" if status == "failed" else ""))
            continue
        pmid = str(res.get("id") or (res.get("message") or {}).get("id") or "")
        db.execute("UPDATE outbox SET status='sent', sent_at=?, attempts=attempts+1, last_error=''"
                   " WHERE id=?", (int(time.time()), r["id"]))
        db.execute("UPDATE messages SET delivery='sent',"
                   " provider_message_id=COALESCE(provider_message_id, ?) WHERE id=?",
                   (pmid or None, r["message_id"]))
        db.commit()
        sent += 1
        log("outbox #%s → chat=%s: доставлено (msg=%s)" % (r["id"], r["chat_key"], pmid or "?"))
    db.close()
    return sent


def self_user_id():
    """[CHECK] GET /core/v1/accounts/self → id авторизованного аккаунта."""
    data = api_get("/core/v1/accounts/self")
    uid = data.get("id")
    if not uid:
        raise ApiFail("accounts/self не вернул id: %s" % json.dumps(data, ensure_ascii=False)[:200])
    return uid


def as_list(data, key):
    """Ответ может быть списком или объектом с ключом — принимаем оба варианта [CHECK]."""
    if isinstance(data, list):
        return data
    return data.get(key) or []


def list_chats(uid):
    """[CHECK] пагинация limit/offset — по доке; за один ответ отдают максимум 100 чатов."""
    out, offset = [], 0
    while True:
        batch = as_list(api_get("/messenger/v2/accounts/%s/chats" % uid,
                                {"limit": 100, "offset": offset}), "chats")
        out += batch
        if len(batch) < 100:
            return out
        offset += 100


def list_messages(uid, chat_id):
    data = api_get("/messenger/v3/accounts/%s/chats/%s/messages/" % (uid, chat_id), {"limit": 100})
    msgs = as_list(data, "messages")
    return sorted(msgs, key=lambda m: m.get("created") or 0)


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_PATH)


def push(envelope):
    """Конверт → CRM. Возвращает ответ CRM; сбой — ApiFail, чат докрутится в следующем цикле."""
    return adapters.push_chat(envelope)


def sync_chat(state, uid, chat, since_ts, import_mode=False):
    chat_id = str(chat.get("id"))
    entry = state.setdefault(chat_id, {"last_ts": 0, "ids": []})
    seen = set(entry["ids"])
    try:
        msgs = list_messages(uid, chat_id)
    except ApiFail as e:
        if "HTTP 402" in str(e):
            raise SubscriptionRequired(str(e))
        log("chat=%s: не смог прочитать сообщения: %s" % (chat_id, e))
        return 0
    # в режиме импорта берём всё окно since_ts, игнорируя last_ts прошлых проходов;
    # от повторов защищают seen-ids и UNIQUE(provider_message_id) в CRM
    floor = since_ts if import_mode else max(entry["last_ts"], since_ts)
    pushed = 0
    for m in msgs:
        mid = str(m.get("id") or "")
        if not mid or mid in seen or (m.get("created") or 0) <= floor:
            continue
        if m.get("type") == "system":  # [FACT] type есть в v3; system — уведомления Авито, не переписка
            entry["ids"] = (entry["ids"] + [mid])[-200:]
            entry["last_ts"] = max(entry["last_ts"], m.get("created") or 0)
            continue
        envelope = adapters.avito(adapters.avito_message(chat, m, uid))
        try:
            res = push(envelope)
        except Exception as e:
            log("chat=%s msg=%s: CRM не приняла (%s) — повторю в следующем цикле" % (chat_id, mid, e))
            break
        log("chat=%s msg=%s %s → deal=%s%s" % (chat_id, mid, envelope.get("direction") or "in",
                                               res.get("deal_id"),
                                               " (дубль)" if res.get("duplicate") else ""))
        entry["ids"] = (entry["ids"] + [mid])[-200:]
        entry["last_ts"] = max(entry["last_ts"], m.get("created") or 0)
        pushed += 1
    return pushed


def sync_once(import_recent_hours=None):
    uid = self_user_id()
    delivered = flush_outbox(uid)
    chats = list_chats(uid)
    state = load_state()
    since_ts = int(time.time() - import_recent_hours * 3600) if import_recent_hours else 0
    fresh = not state  # первый запуск без --import-recent: не тащим историю, только новое
    total, no_sub = 0, 0
    for chat in chats:
        if fresh and not import_recent_hours:
            try:
                msgs = list_messages(uid, chat.get("id"))
            except ApiFail:
                continue
            newest = max((m.get("created") or 0 for m in msgs), default=0)
            state[str(chat.get("id"))] = {"last_ts": newest,
                                          "ids": [str(m.get("id")) for m in msgs[-200:] if m.get("id")]}
            continue
        try:
            total += sync_chat(state, uid, chat, since_ts, import_mode=bool(import_recent_hours))
        except SubscriptionRequired:
            no_sub += 1
    save_state(state)
    log("проход завершён: чатов %d, новых сообщений в CRM %d, доставлено ответов %d"
        % (len(chats), total, delivered))
    if no_sub:
        log("без подписки с API мессенджера (HTTP 402) пропущено чатов: %d из %d — "
            "тариф подключается в кабинете Авито, синк их подхватит автоматически" % (no_sub, len(chats)))
    return total


def main():
    ap = argparse.ArgumentParser(description="Синхронизация сообщений Авито → CRM")
    ap.add_argument("--once", action="store_true", help="один проход и выход")
    ap.add_argument("--import-recent", type=float, metavar="ЧАСЫ",
                    help="забрать сообщения за последние N часов (в т.ч. при первом запуске)")
    args = ap.parse_args()
    if not CLIENT_ID or not CLIENT_SECRET:
        print("Задайте AVITO_CLIENT_ID и AVITO_CLIENT_SECRET в окружении — ключи приложения "
              "с developers.avito.ru. В код их вписывать нельзя.", file=sys.stderr)
        sys.exit(2)
    if not adapters.WEBHOOK_TOKEN:
        print("Задайте CRM_WEBHOOK_TOKEN (Админка → Настройки → токен вебхука).", file=sys.stderr)
        sys.exit(2)
    try:
        if args.once or args.import_recent:
            sync_once(args.import_recent)
            return
        log("старт цикла, пауза %d c; state: %s" % (INTERVAL, STATE_PATH))
        while True:
            try:
                sync_once()
            except ApiFail as e:
                log("цикл не удался: %s" % e)
            time.sleep(INTERVAL)
    except ApiFail as e:
        if "HTTP 403" in str(e):
            print("Авито ответил 403: у приложения нет доступа к Messenger API. "
                  "Запросите у Авито scope messenger:read/messenger:write для client_id %s "
                  "(developers.avito.ru → ваше приложение → доступы)." % CLIENT_ID, file=sys.stderr)
            sys.exit(3)
        print("Ошибка: %s" % e, file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
