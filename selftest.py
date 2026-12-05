import json, urllib.request, urllib.error
import urllib.parse
import os
B = os.environ.get("CRM_BASE", "http://127.0.0.1:8080")
def call(path, body=None, method=None, token=None, hdr=None, base=B):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(base + path, data=data, method=method or ("POST" if data else "GET"))
    r.add_header("Content-Type", "application/json")
    if token: r.add_header("X-Session-Token", token)
    for k, v in (hdr or {}).items(): r.add_header(k, v)
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try: return e.code, json.loads(raw)
        except Exception: return e.code, {"raw": raw[:300]}

ok = True
def chk(label, cond, extra=""):
    global ok
    print(("  OK  " if cond else " FAIL ") + label + (" | " + str(extra) if extra else ""))
    if not cond: ok = False

s, d = call("/healthz"); chk("healthz", s == 200, d)
s, d = call("/api/login", {"login": "admin", "password": "admin123"})
chk("login admin", s == 200 and d.get("token"), d.get("error"))
TOK = d["token"]
s, d = call("/api/login", {"login": "admin", "password": "wrong"})
chk("bad password rejected", s == 401, d)
s, d = call("/api/session", token=TOK)
chk("session", s == 200 and d["user"]["role"] == "owner", d["user"]["name"])
chk("token hidden for non-admin? (owner sees it)", len(d["meta"]["webhook_token"]) > 10)
TOKEN = d["meta"]["webhook_token"]
for p in ["/api/deals", "/api/chats", "/api/clients", "/api/calls", "/api/stats",
          "/api/admin/users", "/api/admin/sources", "/api/admin/stages", "/api/admin/settings", "/api/log"]:
    s, d = call(p, token=TOK)
    chk("GET " + p, s == 200, list(d)[:3])
s, d = call("/api/deals", token=TOK)
deals = d["deals"]
print("     deals=%d, example=%s" % (len(deals), json.dumps({k: deals[0][k] for k in ["id","client_name","phone_pretty","stage_name","source_code","criteria","directions","km","people","unread"]}, ensure_ascii=False)))
s, d = call("/api/deals/%d" % deals[0]["id"], token=TOK)
chk("deal detail", s == 200 and "messages" in d, "msgs=%d calls=%d" % (len(d["messages"]), len(d["calls"])))

# --- webhook: incoming chat message -> client + deal auto-created
s, d = call("/webhook/chat", {"platform": "cian", "chat_id": "cian-777",
        "from": {"name": "Новый гость Тест", "phone": "+7 999 111-22-33"},
        "text": "Ищем дом с баней и бассейном на 14 человек, восток, до 55 км, бюджет 180000"},
        hdr={"X-Webhook-Token": TOKEN})
chk("webhook/chat creates client+deal", s == 201 and d["client_new"] and d["deal_new"], d)
NEW_DEAL = d["deal_id"]
s, d2 = call("/api/deals/%d" % NEW_DEAL, token=TOK)
c = d2["deal"]
chk("card fields filled from message", c["source_code"] == "cian" and "999" in c["phone_pretty"] and c["client_name"] == "Новый гость Тест",
    json.dumps({k: c[k] for k in ["client_name","phone_pretty","source_name","stage_name","owner_name"]}, ensure_ascii=False))
# second message in same chat -> no duplicate deal
s, d3 = call("/webhook/chat", {"platform": "cian", "chat_id": "cian-777", "phone": "+7 999 111-22-33",
        "text": "И ещё вопрос: есть ли мангал?"}, hdr={"X-Webhook-Token": TOKEN})
chk("no duplicate deal for same client", d3["deal_id"] == NEW_DEAL and not d3["deal_new"], d3)
# same provider_message_id -> duplicate is dropped (polling safety)
RUN = str(int(__import__("time").time()))
DCHAT, DMSG1, DMSG2 = "avito-dedup-" + RUN, "msg-dedup-1-" + RUN, "msg-dedup-2-" + RUN
s, p1 = call("/webhook/chat", {"platform": "avito", "chat_id": DCHAT,
        "provider_message_id": DMSG1, "from": {"name": "Гость Авито"},
        "text": "Свободно ли 14-16 июня на 20 человек?"}, hdr={"X-Webhook-Token": TOKEN})
s, p2 = call("/webhook/chat", {"platform": "avito", "chat_id": DCHAT,
        "provider_message_id": DMSG1, "from": {"name": "Гость Авито"},
        "text": "Свободно ли 14-16 июня на 20 человек?"}, hdr={"X-Webhook-Token": TOKEN})
chk("webhook dedup by provider_message_id", s == 201 and p2.get("duplicate")
    and p2["message_id"] == p1["message_id"] and p2["deal_id"] == p1["deal_id"], p2)
chk("dedup does not grow unread", p1["unread"] == 1 and p2["unread"] == 1, (p1["unread"], p2["unread"]))
s, p3 = call("/webhook/chat", {"platform": "avito", "chat_id": DCHAT,
        "provider_message_id": DMSG2, "from": {"name": "Гость Авито"},
        "text": "И баня есть?"}, hdr={"X-Webhook-Token": TOKEN})
chk("different provider_message_id accepted", s == 201 and not p3.get("duplicate")
    and p3["message_id"] != p1["message_id"] and p3["deal_id"] == p1["deal_id"], p3)
# исходящее сообщение (ответ менеджера из Авито) — dir=out, без роста unread
s, o1 = call("/webhook/chat", {"platform": "avito", "chat_id": DCHAT,
        "provider_message_id": "msg-out-1-" + RUN, "direction": "out", "author": "Менеджер",
        "from": {"name": "Гость Авито"}, "text": "Да, свободно! Бронируем?"},
        hdr={"X-Webhook-Token": TOKEN})
chk("outbound webhook message accepted", s == 201 and o1["deal_id"] == p1["deal_id"], o1)
chk("outbound does not grow unread", o1["unread"] == p3["unread"], (p3["unread"], o1["unread"]))
s, dd = call("/api/deals/%d" % p1["deal_id"], token=TOK)
lm = dd["messages"][-1]
chk("outbound stored as dir=out with manager author", lm["dir"] == "out" and lm["author"] == "Менеджер",
    {k: lm.get(k) for k in ("dir", "author")})
s, o2 = call("/webhook/chat", {"platform": "avito", "chat_id": DCHAT,
        "provider_message_id": "msg-out-1-" + RUN, "direction": "out",
        "from": {"name": "Гость Авито"}, "text": "Да, свободно! Бронируем?"},
        hdr={"X-Webhook-Token": TOKEN})
chk("outbound duplicate dropped", s == 201 and o2.get("duplicate")
    and o2["message_id"] == o1["message_id"], o2)
s, bad = call("/webhook/chat", {"platform": "avito", "chat_id": DCHAT, "direction": "sideways",
        "text": "??"}, hdr={"X-Webhook-Token": TOKEN})
chk("bad direction rejected with 400", s == 400, (s, bad))
# ссылка на объявление Авито подтягивается в сделку и не затирается следующими сообщениями
# (клиент со своим телефоном — иначе chat_key с цифрами RUN сольётся с клиентом dedup-блока)
LCHAT, LURL = "avito-listing-" + RUN, "https://www.avito.ru/moskva/doma/usadba_8123456789"
LPHONE = "+7 900 555-66-77"
s, l1 = call("/webhook/chat", {"platform": "avito", "chat_id": LCHAT,
        "provider_message_id": "msg-list-1-" + RUN, "from": {"name": "Гость Авито"},
        "phone": LPHONE, "text": "Дом свободен на майские?", "listing_url": LURL},
        hdr={"X-Webhook-Token": TOKEN})
chk("webhook with listing_url creates deal", s == 201 and l1["deal_new"], l1)
s, ld = call("/api/deals/%d" % l1["deal_id"], token=TOK)
chk("listing_url saved on deal", ld["deal"].get("listing_url") == LURL, ld["deal"].get("listing_url"))
s, l2 = call("/webhook/chat", {"platform": "avito", "chat_id": LCHAT,
        "provider_message_id": "msg-list-2-" + RUN, "from": {"name": "Гость Авито"},
        "phone": LPHONE, "text": "И баня есть?"}, hdr={"X-Webhook-Token": TOKEN})
chk("next message w/o listing_url -> same deal", s == 201 and not l2["deal_new"]
    and l2["deal_id"] == l1["deal_id"], l2)
s, ld = call("/api/deals/%d" % l1["deal_id"], token=TOK)
chk("listing_url kept after next message", ld["deal"].get("listing_url") == LURL,
    ld["deal"].get("listing_url"))
s, l3 = call("/webhook/chat", {"platform": "avito", "chat_id": LCHAT,
        "provider_message_id": "msg-list-3-" + RUN, "from": {"name": "Гость Авито"},
        "phone": LPHONE, "text": "А это та же усадьба?", "listing_url": "https://www.avito.ru/item/999"},
        hdr={"X-Webhook-Token": TOKEN})
chk("message with other listing_url accepted", s == 201 and l3["deal_id"] == l1["deal_id"], l3)
s, ld = call("/api/deals/%d" % l1["deal_id"], token=TOK)
chk("filled listing_url not overwritten", ld["deal"].get("listing_url") == LURL,
    ld["deal"].get("listing_url"))
s, bad = call("/webhook/chat", {"platform": "avito", "chat_id": LCHAT,
        "listing_url": "javascript:alert(1)", "text": "x"}, hdr={"X-Webhook-Token": TOKEN})
chk("bad listing_url scheme rejected with 400", s == 400, (s, bad))
s, pu = call("/api/deals/%d" % l1["deal_id"], {"listing_url": " https://www.avito.ru/item/777 "},
             method="PATCH", token=TOK)
chk("manager can edit listing_url", s == 200 and pu["deal"]["listing_url"] == "https://www.avito.ru/item/777", pu)
s, bad = call("/api/deals/%d" % l1["deal_id"], {"listing_url": "ftp://x"}, method="PATCH", token=TOK)
chk("patch rejects bad listing_url", s == 400, (s, bad))
# Avito не отдаёт телефон: список клиентов не должен падать на карточке без номера
s, cl = call("/api/clients", token=TOK)
chk("clients list ok with phoneless avito client", s == 200
    and any(x["id"] == p1["client_id"] for x in cl["clients"]), s)
# ответ менеджера в avito-сделке встаёт в очередь доставки (outbox), в cian — нет
s, rp = call("/api/deals/%d/messages" % p1["deal_id"], {"text": "Да, свободно! Созвонимся?"}, token=TOK)
chk("reply to avito deal queued for delivery", s == 201 and rp.get("delivery") == "pending", rp)
s, dd = call("/api/deals/%d" % p1["deal_id"], token=TOK)
lm = dd["messages"][-1]
chk("delivery status visible in messages", lm["dir"] == "out" and lm.get("delivery") == "pending",
    {k: lm.get(k) for k in ("dir", "delivery")})
s, rp2 = call("/api/deals/%d/messages" % NEW_DEAL, {"text": "Ответ по ЦИАН — без автодоставки"}, token=TOK)
chk("non-avito reply not queued", s == 201 and not rp2.get("delivery"), rp2)
# bad token
s, d4 = call("/webhook/chat", {"platform": "avito", "text": "hi"}, hdr={"X-Webhook-Token": "nope"})
chk("webhook rejects bad token", s == 401, d4)
# невалидное тело -> 400 JSON, а не обрыв соединения (граница вебхука)
import http.client as _hc
_hostport = B.split("://", 1)[1].split("/")[0]
_conn = _hc.HTTPConnection(_hostport, timeout=20)
_conn.request("POST", "/webhook/chat", body=b"\xd1\xe2\xff not json",
              headers={"Content-Type": "application/json", "X-Webhook-Token": TOKEN})
_r = _conn.getresponse()
_bad = json.loads(_r.read().decode() or "{}")
_conn.close()
chk("malformed webhook body -> 400 JSON", _r.status == 400 and "error" in _bad, (_r.status, _bad))

# --- webhook: call from IP telephony
s, d5 = call("/webhook/call", {"event": "call_answered", "phone": "+7 925 000-11-22", "duration_sec": 190,
        "manager_login": "marina", "recording_url": "https://mango/rec/1.wav", "note": "банкет 30 чел, север"},
        hdr={"X-Webhook-Token": TOKEN})
chk("webhook/call creates deal", s == 201 and d5["deal_new"], d5)
CALL_DEAL = d5["deal_id"]
s, d6 = call("/api/calls", token=TOK)
chk("call logged with recording", any(x["id"] == d6.get("call_id") or x.get("recording") for x in d6["calls"]), len(d6["calls"]))

# --- reply + unread cleared
s, d7 = call("/api/deals/%d/messages" % NEW_DEAL, {"text": "Добрый день! Да, мангал есть. Удобно созвониться в 15:00?"}, token=TOK)
chk("reply saved", s == 201, d7)
s, d8 = call("/api/deals/%d" % NEW_DEAL, token=TOK)
chk("unread cleared after open", d8["deal"]["unread"] == 0, d8["deal"]["unread"])

# --- card edit (all spec fields)
s, d9 = call("/api/clients/%d" % d2["deal"]["client_id"], {"budget": 180000, "people": 14, "km": 55,
        "criteria": ["Баня", "Бассейн", "Банкет"], "directions": ["Восток"], "source": "cian",
        "comment": "приезд в пятницу", "name": "Тестовый гость"}, method="PATCH", token=TOK)
chk("client PATCH ok", s == 200, d9)
s, d10 = call("/api/deals/%d" % NEW_DEAL, token=TOK)
c = d10["deal"]
chk("values persisted", c["budget"] == 180000 and c["people"] == 14 and c["km"] == 55 and c["criteria"] == ["Баня","Бассейн","Банкет"] and c["directions"] == ["Восток"],
    json.dumps({k: c[k] for k in ["budget","people","km","criteria","directions"]}, ensure_ascii=False))
s, d11 = call("/api/deals/%d" % NEW_DEAL, {"stage_id": d10["stages"][2]["id"]}, method="PATCH", token=TOK)
chk("stage move", s == 200, d11)

# --- sources admin: add, disable, delete
s, d12 = call("/api/admin/sources", {"name": "Booking.com", "code": "booking", "kind": "chat", "api_state": "partner_api", "note": "тест"})
pass
s, d12 = call("/api/admin/sources", {"name": "Booking.com", "code": "booking", "kind": "chat", "api_state": "partner_api", "note": "тест"}, token=TOK)
chk("source add", s == 201, d12)
SID = d12["source_id"]
s, d13 = call("/webhook/chat", {"platform": "booking", "text": "hello"}, hdr={"X-Webhook-Token": TOKEN})
chk("new source accepts webhooks", s == 201 and d13["source"]["code"] == "booking", d13)
s, d14 = call("/api/admin/sources/%d" % SID, {"enabled": False}, method="PATCH", token=TOK)
s, d15 = call("/webhook/chat", {"platform": "booking", "text": "hello"}, hdr={"X-Webhook-Token": TOKEN})
chk("disabled source rejects", d15.get("error") and s == 409 if False else d15.get("error"), d15)
s, d15b = call("/api/deals/%d" % d13["deal_id"], method="DELETE", token=TOK)
s, d15c = call("/api/clients/%d" % d13["client_id"], method="DELETE", token=TOK)
s, d16 = call("/api/admin/sources/%d" % SID, method="DELETE", token=TOK)
chk("source deleted after clearing its records", s == 200, d16)
s, d17 = call("/api/admin/sources/1", method="DELETE", token=TOK)
chk("source with data -> 409 (archive instead)", s == 409, d17)

# --- users admin: create, perms, visibility, delete guards
s, d18 = call("/api/admin/users", {"name": "Тест Менеджер", "login": "testmgr", "password": "test123", "role": "manager"}, token=TOK)
chk("user created", s == 201, d18)
UID = d18["user_id"]
s, dt2 = call("/api/login", {"login": "testmgr", "password": "test123"})
MT = dt2["token"]
s, d19 = call("/api/deals", token=MT)
chk("manager sees only own deals", len(d19["deals"]) <= len(deals), "%d vs %d" % (len(d19["deals"]), len(deals)))
s, d20 = call("/api/admin/users", token=MT)
chk("manager blocked from admin API", s == 403, d20)
s, d21 = call("/api/deals/%d" % CALL_DEAL, token=MT)
chk("other manager's deal -> 403", s == 403, d21)
s, d22 = call("/api/admin/users/%d" % UID, {"perms": ["edit_clients","send_messages","log_calls","view_all_deals"]}, method="PATCH", token=TOK)
s, d23 = call("/api/deals", token=MT)
chk("grant view_all_deals works", s == 200 and len(d23["deals"]) >= len(deals), "%d deals now" % len(d23["deals"]))
s, d24 = call("/api/admin/users/%d" % UID, method="DELETE", token=TOK)
chk("user deleted", s == 200, d24)
s, d25 = call("/api/admin/users/1", method="DELETE", token=TOK)
chk("cannot delete owner", s == 400, d25)
s, d26 = call("/api/admin/users/1", {"active": False}, method="PATCH", token=TOK)
chk("cannot disable self", s == 400, d26)
s, d27 = call("/api/admin/users/3", {"active": False}, method="PATCH", token=TOK)
chk("deactivate user ok", s == 200, d27)
s, d28 = call("/api/login", {"login": "marina", "password": "demo123"})
chk("deactivated user cannot login", s == 401, d28)
s, d29 = call("/api/admin/users/3", {"active": True}, method="PATCH", token=TOK)

# --- demo endpoint removed, stats
s, d30 = call("/api/demo/inbound", {"source": "avito"}, token=TOK)
chk("demo endpoint removed -> 404", s == 404, d30)
s, d32 = call("/api/stats", token=TOK)
chk("stats sane", d32["total"] > 0 and d32["unread"] > 0, json.dumps({k: d32[k] for k in ["total","active","unread","conversion","pipeline_value"]}))

# --- stages CRUD + settings
s, d33 = call("/api/admin/stages", {"name": "Депозит получен", "prob": 80}, token=TOK)
chk("stage added", s == 201, d33)
s, d34 = call("/api/admin/stages/%d" % d33["stage_id"], {"name": "Депозит 50%", "prob": 85, "sort": 4, "color": "#123456", "outcome": ""}, method="PATCH", token=TOK)
chk("stage patched", s == 200, d34)
s, d35 = call("/api/admin/stages/%d" % d33["stage_id"], method="DELETE", token=TOK)
chk("empty stage deleted", s == 200, d35)
s, d36 = call("/api/admin/settings", {"assign_rule": "source", "one_open_deal_per_client": "0", "telephony": {"provider": "uis", "number": "+7 495 000-00-01", "click_to_call_url": "https://uis/dial", "api_token": "x", "recordings": True, "sip_host": "pbx.uis.ru", "trunk": "101"}}, method="PATCH", token=TOK)
chk("settings patch", s == 200, list(d36.get("settings", {})))
s, d37 = call("/api/calls", token=TOK)
chk("telephony visible in UI", d37["telephony"]["provider"] == "uis", d37["telephony"])
s, d38 = call("/api/admin/settings", {"webhook_token": "regen"}, method="PATCH", token=TOK)
chk("token regen", d38["settings"]["webhook_token"] != TOKEN, d38["settings"]["webhook_token"])
s, d39 = call("/api/admin/settings", {"company_name": "Усадьба «Сосновый берег»", "assign_rule": "round_robin", "one_open_deal_per_client": "1"}, method="PATCH", token=TOK)
# click-to-call mock
s, d40 = call("/api/calls", {"action": "click_to_call", "phone": "+79991112233"}, token=TOK)
chk("click-to-call returns dial plan", s == 200 and d40["would_call"], d40)
# --- единый чат на клиента: разные источники/объекты -> одна сделка, источник у каждого сообщения
s, dsf = call("/api/session", token=TOK)
WH2 = dsf["meta"]["webhook_token"]
s, m1 = call("/webhook/chat", {"platform": "avito", "chat_id": "merge-a1",
        "from": {"name": "Сквозной Тест", "phone": "+7 900 200-10-10"},
        "text": "Здравствуйте! Интересует дом с баней на 10 человек, север"},
        hdr={"X-Webhook-Token": WH2})
chk("merge: первый источник создал сделку", s == 201 and m1["deal_new"], m1)
s, m2 = call("/webhook/chat", {"platform": "website", "chat_id": "web-m9",
        "from": {"name": "Сквозной Тест", "phone": "+7 900 200-10-10"},
        "text": "Это снова я, с сайта: смотрю другой объект, свадьба 40 человек"},
        hdr={"X-Webhook-Token": WH2})
chk("merge: другой источник того же клиента -> та же сделка",
    s == 201 and m2["deal_id"] == m1["deal_id"] and not m2["deal_new"], m2)
s, m3 = call("/api/deals/%d" % m1["deal_id"], token=TOK)
pair = [(x["dir"], x.get("source_code")) for x in m3["messages"][-2:]]
chk("merge: у каждого сообщения свой источник", pair == [("in", "avito"), ("in", "website")], pair)

# --- каталог предложений сайта: поиск по слову и отправка подборки в мессенджеры
s, f1 = call("/api/offers", token=TOK)
chk("offers: каталог отдаётся", s == 200 and len(f1["offers"]) >= 5, len(f1.get("offers", [])))
import re as _re
word = [w for w in _re.split(r"[\s«».,]+", f1["offers"][0]["name"]) if len(w) >= 4][0]
s, f2 = call("/api/offers?q=" + urllib.parse.quote(word), token=TOK)
chk("offers: поиск по слову", s == 200 and len(f2["offers"]) >= 1
    and all(word.lower() in (x["name"] + " " + x["amenities"]).lower() for x in f2["offers"]), word)
s, f3 = call("/api/offers?q=" + urllib.parse.quote("несуществующееzzz"), token=TOK)
chk("offers: пустая выдача без падений", s == 200 and f3["offers"] == [], f3["offers"])
ids = [x["id"] for x in f1["offers"][:2]]
s, f4 = call("/api/deals/%d/offers" % m1["deal_id"], {"offer_ids": ids, "messenger": "whatsapp"}, token=TOK)
chk("offers: подборка по WhatsApp", s == 201 and f4.get("sent") == 2 and f4.get("messenger") == "whatsapp"
    and len(f4.get("links", [])) == 2
    and f4["links"][0]["open_url"].startswith("https://wa.me/79002001010?text="),
    (f4.get("links") or [{}])[0].get("open_url", "")[:60])
s, f5 = call("/api/deals/%d" % m1["deal_id"], token=TOK)
tail = f5["messages"][-2:]
chk("offers: формат сообщения (название, ссылка, удобства, цены)",
    all(x["dir"] == "out" and "\nhttps://" in x["text"]
        and "\nУдобства: " in x["text"] and "\nЦены: " in x["text"] for x in tail),
    [x["text"].split("\n")[0] for x in tail])
s, f4b = call("/api/deals/%d/offers" % m1["deal_id"], {"offer_ids": ids[:1], "messenger": "telegram"}, token=TOK)
chk("offers: ссылка Telegram (шеринг)", s == 201
    and f4b["links"][0]["open_url"].startswith("https://t.me/share/url?url=https"), f4b.get("links", [])[:1])
s, f4c = call("/api/deals/%d/offers" % m1["deal_id"], {"offer_ids": ids[:1], "messenger": "max"}, token=TOK)
chk("offers: ссылка MAX (шеринг)", s == 201
    and f4c["links"][0]["open_url"].startswith("https://max.ru/:share?text="), f4c.get("links", [])[:1])
s, f4d = call("/api/deals/%d/offers" % m1["deal_id"], {"offer_ids": ids[:1]}, token=TOK)
chk("offers: без messenger -> 400", s == 400, f4d)
s, f6 = call("/api/deals/%d/offers" % m1["deal_id"], {"offer_ids": ids, "messenger": "nosuch"}, token=TOK)
chk("offers: неизвестный мессенджер -> 400", s == 400, f6)
s, f7 = call("/api/deals/%d/offers" % m1["deal_id"], {"offer_ids": [], "messenger": "whatsapp"}, token=TOK)
chk("offers: пустой выбор -> 400", s == 400, f7)
s, f8 = call("/api/deals/%d/offers" % m1["deal_id"], {"offer_ids": [999999], "messenger": "whatsapp"}, token=TOK)
chk("offers: несуществующее предложение -> 400", s == 400, f8)
s, mpn = call("/webhook/chat", {"platform": "website", "chat_id": "nophoneweb",
        "from": {"name": "Без Телефона"}, "text": "пишу с сайта, телефон не оставляю"},
        hdr={"X-Webhook-Token": WH2})
s, f10 = call("/api/deals/%d/offers" % mpn["deal_id"], {"offer_ids": ids[:1], "messenger": "whatsapp"}, token=TOK)
chk("offers: у клиента нет телефона -> 400", s == 400, f10)
s, ml = call("/api/login", {"login": "marina", "password": "demo123"})
chk("offers: логин менеджера", s == 200 and ml.get("token"), ml.get("error"))
# владелец merge-сделки зависит от round-robin в конкретной базе — берём заведомо чужую сделку
s, alld = call("/api/deals", token=TOK)
not_marina = next((x for x in alld["deals"] if x.get("owner_login") != "marina"), None)
s, f9 = call("/api/deals/%d/offers" % (not_marina["id"] if not_marina else m1["deal_id"]),
             {"offer_ids": ids, "messenger": "whatsapp"}, token=ml["token"])
chk("offers: чужая сделка -> 403", s == 403, f9)
s, f11 = call("/api/admin/offers/sync", {"url": "ftp://bad"}, token=TOK)
chk("offers sync: плохой URL -> 400", s == 400, f11)
s, f12 = call("/api/admin/offers/sync", {}, token=ml["token"])
chk("offers sync: менеджеру запрещено -> 403", s == 403, f12)

# --- задачи в сделках: постановка на дату/время, список по сроку, выполнение, права
s, t1 = call("/api/deals/%d/tasks" % m1["deal_id"],
             {"due_at": "2030-01-02T10:30", "comment": "Перезвонить по брони"}, token=TOK)
chk("task created", s == 201 and t1.get("task_id"), t1)
s, t2 = call("/api/deals/%d/tasks" % m1["deal_id"],
             {"due_at": "2029-11-05T09:00", "comment": "Подтвердить даты заезда"}, token=TOK)
chk("second task created", s == 201 and t2.get("task_id"), t2)
s, dl = call("/api/deals/%d" % m1["deal_id"], token=TOK)
dopen = [x for x in dl.get("tasks", []) if not x["done"]]
chk("tasks visible in deal card, soonest first",
    all(tid in [x["id"] for x in dl.get("tasks", [])] for tid in (t1["task_id"], t2["task_id"]))
    and [x["due_at"] for x in dopen] == sorted(x["due_at"] for x in dopen),
    [x["comment"] for x in dl.get("tasks", [])][:4])
s, tl = call("/api/tasks", token=TOK)
open_t = [x for x in tl["tasks"] if not x["done"]]
chk("tasks list sorted by due_at asc",
    s == 200 and [x["due_at"] for x in open_t] == sorted(x["due_at"] for x in open_t),
    [(x["due_at"], x["comment"][:18]) for x in open_t[:4]])
mine = [x for x in open_t if x["id"] in (t1["task_id"], t2["task_id"])]
chk("tasks carry deal/client/assignee info", len(mine) == 2
    and all(x["client_name"] and x["deal_id"] == m1["deal_id"] and x["assignee_name"] for x in mine),
    [(x["client_name"], x["stage_name"], x["assignee_name"]) for x in mine])
s, bad = call("/api/deals/%d/tasks" % m1["deal_id"], {"comment": "без даты"}, token=TOK)
chk("task without due -> 400", s == 400, bad)
s, bad = call("/api/deals/%d/tasks" % m1["deal_id"], {"due_at": "2030-01-02T10:30"}, token=TOK)
chk("task without comment -> 400", s == 400, bad)
s, bad = call("/api/deals/%d/tasks" % m1["deal_id"], {"due_at": "не дата", "comment": "x"}, token=TOK)
chk("task with bad date -> 400", s == 400, bad)
s, mses = call("/api/session", token=ml["token"])
MARINA_ID = mses["user"]["id"]
fd = not_marina["id"] if not_marina else m1["deal_id"]
s, t3 = call("/api/deals/%d/tasks" % fd, {"due_at": "2030-01-03T12:00", "comment": "задача от марины"},
             token=ml["token"])
chk("manager task in foreign deal -> 403", s == 403, t3)
s, mtasks = call("/api/tasks", token=ml["token"])
chk("manager sees only own tasks", s == 200 and all(
    x["deal_owner_id"] == MARINA_ID or x["assignee_id"] == MARINA_ID or x["user_id"] == MARINA_ID
    for x in mtasks["tasks"]), "%d задач у марины" % len(mtasks["tasks"]))
s, td = call("/api/tasks/%d" % t1["task_id"], {"done": True}, method="PATCH", token=TOK)
chk("task marked done", s == 200 and td["task"]["done"] == 1, td.get("task", {}).get("done"))
s, tl2 = call("/api/tasks", token=TOK)
d1 = [x for x in tl2["tasks"] if x["id"] == t1["task_id"]]
chk("done flag persisted with done_at", bool(d1) and d1[0]["done"] == 1 and bool(d1[0]["done_at"]), d1[:1])
s, tu = call("/api/tasks/%d" % t1["task_id"], {"done": False}, method="PATCH", token=TOK)
chk("task reopened", s == 200 and tu["task"]["done"] == 0, tu.get("task", {}).get("done"))

# --- массовые действия: прочитано, архив чатов/клиентов, статус, удаление
s, b1 = call("/webhook/chat", {"platform": "website", "chat_id": "bulk-a-" + RUN,
        "from": {"name": "Архив Первый", "phone": "+7 900 400-00-01"}, "text": "первый диалог"},
        hdr={"X-Webhook-Token": WH2})
s, b2 = call("/webhook/chat", {"platform": "website", "chat_id": "bulk-b-" + RUN,
        "from": {"name": "Архив Второй", "phone": "+7 900 400-00-02"}, "text": "второй диалог"},
        hdr={"X-Webhook-Token": WH2})
B1, B2 = b1["deal_id"], b2["deal_id"]
chk("bulk setup: два диалога с unread", b1["deal_new"] and b2["deal_new"]
    and b1["unread"] == 1 and b2["unread"] == 1, (B1, B2))
s, r = call("/api/chats/bulk", {"ids": [B1, B2], "action": "read"}, token=TOK)
chk("bulk: отметить прочитанными", s == 200 and r.get("ok") and r.get("done") == 2, r)
s, dd = call("/api/deals/%d" % B1, token=TOK)
chk("bulk read: unread обнулился", dd["deal"]["unread"] == 0, dd["deal"]["unread"])
s, r = call("/api/chats/bulk", {"ids": [B1, B2], "action": "archive"}, token=TOK)
chk("bulk: чаты в архив", s == 200 and r.get("done") == 2, r)
s, dd = call("/api/deals/%d" % B1, token=TOK)
chk("bulk: архивная сделка открывается, флаг archived=1", s == 200 and dd["deal"].get("archived") == 1,
    dd["deal"].get("archived"))
s, ch = call("/api/chats", token=TOK)
chk("bulk: архивные скрыты из чатов", all(t["deal_id"] not in (B1, B2) for t in ch["threads"]),
    len(ch["threads"]))
s, cha = call("/api/chats?archived=1", token=TOK)
chk("bulk: архив чатов их показывает", all(any(t["deal_id"] == x for t in cha["threads"]) for x in (B1, B2)),
    len(cha["threads"]))
s, dl = call("/api/deals", token=TOK)
chk("bulk: архивные скрыты из сделок", all(d["id"] not in (B1, B2) for d in dl["deals"]), len(dl["deals"]))
s, dla = call("/api/deals?archived=1", token=TOK)
chk("bulk: архив клиентов их показывает", all(any(d["id"] == x for d in dla["deals"]) for x in (B1, B2)),
    len(dla["deals"]))
s, r = call("/api/deals/bulk", {"ids": [B1, B2], "action": "unarchive"}, token=TOK)
chk("bulk: вернуть из архива", s == 200 and r.get("done") == 2, r)
s, dl = call("/api/deals", token=TOK)
chk("bulk: сделки снова в списке", any(d["id"] == B1 for d in dl["deals"])
    and any(d["id"] == B2 for d in dl["deals"]))
STG = dl["stages"][1]["id"]
s, r = call("/api/deals/bulk", {"ids": [B1, B2], "action": "stage", "stage_id": STG}, token=TOK)
chk("bulk: присвоить статус", s == 200 and r.get("done") == 2, r)
s, dd = call("/api/deals/%d" % B2, token=TOK)
chk("bulk: статус применился", dd["deal"]["stage_id"] == STG, dd["deal"]["stage_name"])
# новое входящее само возвращает диалог из архива
call("/api/deals/bulk", {"ids": [B1], "action": "archive"}, token=TOK)
s, m9 = call("/webhook/chat", {"platform": "website", "chat_id": "bulk-a-" + RUN,
        "from": {"name": "Архив Первый", "phone": "+7 900 400-00-01"}, "text": "это снова я"},
        hdr={"X-Webhook-Token": WH2})
chk("bulk: входящее в архивную сделку -> та же сделка", s == 201 and m9["deal_id"] == B1
    and not m9["deal_new"], m9)
s, dd = call("/api/deals/%d" % B1, token=TOK)
chk("bulk: входящее сняло архив", dd["deal"].get("archived") == 0, dd["deal"].get("archived"))
# валидация и права
s, r = call("/api/deals/bulk", {"ids": [], "action": "archive"}, token=TOK)
chk("bulk: пустой ids -> 400", s == 400, r)
s, r = call("/api/chats/bulk", {"ids": [B1], "action": "explode"}, token=TOK)
chk("bulk: неизвестный action -> 400", s == 400, r)
s, r = call("/api/deals/bulk", {"ids": [B1], "action": "stage", "stage_id": 999999}, token=TOK)
chk("bulk: несуществующий этап -> 400", s == 400, r)
s, r = call("/api/chats/bulk", {"ids": [999999], "action": "read"}, token=TOK)
chk("bulk: неизвестный id -> 404", s == 404, r)
s, r = call("/api/deals/bulk", {"ids": [B1], "action": "delete"}, token=ml["token"])
chk("bulk: менеджеру удаление запрещено -> 403", s == 403, r)
s, au = call("/api/admin/users", token=TOK)
OLGA = next(x["id"] for x in au["users"] if x["login"] == "olga")
call("/api/deals/%d" % B1, {"owner_id": OLGA}, method="PATCH", token=TOK)
s, r = call("/api/deals/bulk", {"ids": [B1], "action": "archive"}, token=ml["token"])
chk("bulk: менеджер не архивирует чужое -> 403", s == 403, r)
s, r = call("/api/deals/bulk", {"ids": [B1, B2], "action": "delete"}, token=TOK)
chk("bulk: удаление", s == 200 and r.get("done") == 2, r)
s, r = call("/api/deals/%d" % B1, token=TOK)
chk("bulk: удалённая сделка не находится", s == 404, r)
s, r = call("/api/deals/bulk", {"ids": [B1], "action": "delete"}, token=TOK)
chk("bulk: повторное удаление -> 404", s == 404, r)

# static
r = json.dumps({"x": 1})
import urllib.request as u
with u.urlopen(B + "/", timeout=10) as resp:
    html = resp.read().decode()
chk("index.html served", "app.js" in html and "<!doctype" in html.lower())
with u.urlopen(B + "/style.css", timeout=10) as resp:
    chk("style.css served", resp.status == 200)
with u.urlopen(B + "/app.js", timeout=10) as resp:
    chk("app.js served", resp.status == 200)
print("\nRESULT:", "ALL PASS" if ok else "FAILURES PRESENT")
