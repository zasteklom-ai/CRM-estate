#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Синхронизация каталога предложений с сайтом агентства + deep-link'и мессенджеров.

Разбор каталога:
  [FACT] /agency/realty отдаёт HTML: карточка <div class="objects-content">, заголовок
         <a class="link-object-title" href="/doma/<id>">, цена <h6 class="index-price-title">
         («Стоимость: 13 000 руб.»), «Адрес:», «Количество спален:», «Количество спальных мест:»,
         «Площадь участка, сот:».
  [FACT] пагинация — <ul class="pagination-classic"> со ссылками ?page=N (сейчас 9 страниц);
         fetch_catalog() обходит все страницы категории и дедупит объекты по ссылке.
  [CHECK] период цены (сутки/месяц) на странице списка не указан — price_text кладём как есть;
          удобства (баня/бассейн) живут на детальных страницах /doma/<id> — при необходимости
          добавить второй проход по ним.

Deep-link'и для отправки подборки по номеру телефона:
  [FACT] WhatsApp: https://wa.me/<phone>?text=<text> — открывает чат с номером с готовым текстом.
  [FACT] Telegram: https://t.me/share/url?url=<url>&text=<text> — экран «Поделиться» (прямого
         deep-link на чат по номеру у Telegram нет — клиент должен быть в контактах).
  [FACT] MAX: https://max.ru/:share?text=<text> — экран «Отправить в MAX» (dev.max.ru/help/deeplinks).
  Программная отправка без действия менеджера — только через официальные API ботов
  (WA Business API, Telegram Bot API, MAX Bot API) — отдельная интеграция с токенами.

Тест парсера: python3 integrations/site_offers.py
"""
from __future__ import annotations
import re
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urljoin

UA = "UsadbaCRM/0.1 (+offer-catalog-sync)"
TIMEOUT = 20

FIELDS = {
    "адрес:": "address",
    "количество спален:": "bedrooms",
    "количество спальных мест:": "sleeps",
    "площадь участка, сот:": "plot",
}


def fetch_page(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


PAGE_LINK = re.compile(r'href="([^"]*[?&]page=(\d+)[^"]*)"')


def catalog_page_urls(site_url: str, first_html: str, max_pages: int = 50):
    """URL всех страниц категории: первая + номера из пагинации (ul.pagination-classic)."""
    pages = {1: site_url}
    for href, n in PAGE_LINK.findall(first_html):
        n = int(n)
        if 1 < n <= max_pages:
            pages[n] = urljoin(site_url, href.replace("&amp;", "&"))
    return [pages[i] for i in sorted(pages)]


def fetch_catalog(site_url: str, max_pages: int = 50) -> list:
    """Вся категория: все страницы пагинации, объекты дедупятся по ссылке."""
    first = fetch_page(site_url)
    offers = parse_offers(first, site_url)
    seen = {o["url"] for o in offers}
    for url in catalog_page_urls(site_url, first, max_pages)[1:]:
        batch = parse_offers(fetch_page(url), site_url)
        fresh = [o for o in batch if o["url"] not in seen]
        if not fresh:
            break
        offers.extend(fresh)
        seen.update(o["url"] for o in fresh)
    return offers


class _CatalogParser(HTMLParser):
    """Вытаскивает карточки объектов из HTML каталога (разметка goroda-mira.ru)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards = []
        self._card = None
        self._depth = 0
        self._capture = None   # куда пишем текст: title/price/b/span
        self._last_b = ""

    def handle_starttag(self, tag, attrs):
        cls = dict(attrs).get("class", "") or ""
        if tag == "div":
            if self._card is not None:
                self._depth += 1
            elif "objects-content" in cls:
                self._card = {"href": ""}
                self._depth = 1
            return
        if self._card is None:
            return
        if tag == "a" and "link-object-title" in cls:
            self._card["href"] = dict(attrs).get("href", "")
            self._capture = "title"
        elif tag == "h6" and "index-price-title" in cls:
            self._capture = "price"
        elif tag == "b":
            self._capture = "b"
        elif tag == "span" and self._last_b in FIELDS:
            self._capture = "span"

    def handle_data(self, data):
        if self._card is None or not self._capture:
            return
        text = data.strip()
        if not text:
            return
        if self._capture == "b":
            self._last_b = text.lower()
            self._capture = None
            return
        if self._capture == "span":
            field = FIELDS.get(self._last_b)
            if field:
                self._card[field] = text
            self._capture = None
            return
        self._card[self._capture] = (self._card.get(self._capture) or "") + text

    def handle_endtag(self, tag):
        if tag == "b":
            # адрес лежит текстом сразу после </b> в родительском div — продолжаем захват
            self._capture = "address" if self._last_b == "адрес:" else None
        elif tag in ("a", "h6", "span"):
            self._capture = None
        elif tag == "div" and self._card is not None:
            if self._capture == "address":
                self._capture = None
            self._depth -= 1
            if self._depth <= 0:
                self.cards.append(self._card)
                self._card = None
                self._last_b = ""


def parse_offers(html: str, base_url: str) -> list:
    """HTML каталога -> [{name, url, price_text, amenities, capacity}]."""
    p = _CatalogParser()
    p.feed(html)
    out = []
    for c in p.cards:
        title = (c.get("title") or "").strip()
        href = (c.get("href") or "").strip()
        if not title or not href:
            continue
        bits = []
        if c.get("address"):
            bits.append(c["address"].strip())
        if c.get("bedrooms"):
            bits.append("%s спален" % c["bedrooms"].strip())
        if c.get("sleeps"):
            bits.append("%s спальных мест" % c["sleeps"].strip())
        if c.get("plot"):
            bits.append("участок %s сот" % c["plot"].strip())
        price = (c.get("price") or "").replace("Стоимость:", "").strip()
        sleeps = re.sub(r"\D", "", c.get("sleeps") or "")
        out.append({
            "name": title,
            "url": urljoin(base_url, href),
            "price_text": price or "по запросу",
            "amenities": " · ".join(bits) or "—",
            "capacity": int(sleeps) if sleeps else None,
        })
    return out


if __name__ == "__main__":
    sample = """
    <div class="objects-content"> <a class="picture" href="/doma/1648"><span class="object-number">ID 1648</span></a>
      <h5><a href="/doma/1648" class="link-object-title">Сдается дом, 110 кв.м., /2 эт</a></h5>
      <h6 class="index-price-title">Стоимость: 13 000 руб.</h6>
      <div><b>Адрес:</b> деревня Снегирёвка, переулок Дубовый, 14</div>
      <p><b>Количество спален:</b> <span>3</span></p>
      <p><b>Количество спальных мест:</b> <span>6</span></p>
      <p><b>Площадь участка, сот:</b> <span>5</span></p>
    </div>
    <div class="objects-content"> <h5><a href="/doma/1641" class="link-object-title">Сдается дом, 150 кв.м., /2 эт</a></h5>
      <h6 class="index-price-title">Стоимость: 24 000 руб.</h6>
      <div><b>Адрес:</b> деревня Алакюля</div>
      <p><b>Количество спален:</b> <span>3</span></p>
    </div>
    """
    got = parse_offers(sample, "https://goroda-mira.ru/agency/realty")
    assert len(got) == 2, got
    assert got[0]["url"] == "https://goroda-mira.ru/doma/1648", got[0]
    assert got[0]["capacity"] == 6 and got[0]["price_text"] == "13 000 руб.", got[0]
    assert "3 спален" in got[0]["amenities"] and "Снегирёвка" in got[0]["amenities"], got[0]
    assert got[1]["capacity"] is None and "Алакюля" in got[1]["amenities"], got[1]
    print("parse_offers: %d карточек — OK" % len(got))
    pager = ('<ul class="pagination-classic"><li class="active"><a>1</a></li>'
             '<li><a href="/agency/realty?page=2&amp;sort=Advertisement.created&amp;direction=desc">2</a></li>'
             '<li><a href="/agency/realty?page=3&amp;sort=Advertisement.created&amp;direction=desc">3</a></li></ul>')
    urls = catalog_page_urls("https://goroda-mira.ru/agency/realty", pager)
    assert len(urls) == 3 and urls[0] == "https://goroda-mira.ru/agency/realty" \
        and urls[1] == "https://goroda-mira.ru/agency/realty?page=2&sort=Advertisement.created&direction=desc", urls
    print("catalog_page_urls: %d страниц — OK" % len(urls))
    print(got[0])
