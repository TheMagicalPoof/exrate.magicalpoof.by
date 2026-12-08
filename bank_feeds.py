import json
import math
import os
import re
import time
import xml.etree.ElementTree as ET
from http.client import IncompleteRead
from urllib.parse import urlsplit
from urllib.request import Request


BELARUSBANK_SCALES = {
    "USD": 1, "EUR": 1, "RUB": 100, "CNY": 10, "PLN": 10, "CHF": 1,
    "CAD": 1, "CZK": 100, "JPY": 100, "SEK": 10,
}


def add_quote(rates, code, buy, sell, scale):
    if not re.fullmatch("[A-Z]{3}", code) or code == "BYN":
        return
    try:
        buy, sell, scale = float(buy), float(sell), int(scale)
    except (TypeError, ValueError):
        return
    if not (math.isfinite(buy) and math.isfinite(sell) and 0 < buy <= sell and scale > 0):
        return
    buy, sell = buy / scale, sell / scale
    previous = rates.get(code)
    if previous:
        # Use the less favorable side when city branches quote different prices.
        buy, sell = min(buy, previous["buy"]), max(sell, previous["sell"])
    rates[code] = {"buy": buy, "sell": sell}


def belarusbank_rates(payload):
    rates = {}
    for row in json.loads(payload):
        if row.get("name") != "Минск":
            continue
        for code, scale in BELARUSBANK_SCALES.items():
            add_quote(rates, code, row.get(f"{code}_in"), row.get(f"{code}_out"), scale)
    return rates


def rrb_rates(payload):
    rates = {}
    for branch in ET.fromstring(payload).findall("./filials/filial"):
        if branch.findtext("city") != "Минск":
            continue
        for quote in branch.findall("./rates/value"):
            add_quote(rates, quote.get("iso", ""), quote.get("buy"), quote.get("sell"), quote.get("scale", 1))
    return rates


BANK_FEEDS = {
    "belarusbank": ("Беларусбанк", belarusbank_rates),
    "rrb-bank": ("Банк РРБ", rrb_rates),
}


def configured_feeds():
    try:
        feeds = json.loads(os.environ.get("BANK_EXTRA_FEEDS") or "{}")
        if not isinstance(feeds, dict):
            raise ValueError
        for bank_id, url in feeds.items():
            if bank_id not in BANK_FEEDS or not isinstance(url, str):
                raise ValueError
            parts = urlsplit(url)
            if parts.scheme != "https" or not parts.hostname or parts.username or url != url.strip():
                raise ValueError
        return feeds
    except (TypeError, ValueError):
        raise ValueError("Проверьте настройку BANK_EXTRA_FEEDS.") from None


def bank_updates(feeds, fetch):
    updated = {}
    for bank_id, url in feeds.items():
        name, parse = BANK_FEEDS[bank_id]
        try:
            request = Request(url, headers={"User-Agent": "exrate.magicalpoof.by/1.0"})
            with fetch(request, timeout=12) as response:
                rates = parse(response.read())
            if not {"USD", "EUR", "RUB"} <= rates.keys() or len(rates) <= 3:
                raise ValueError("Набор котировок неполный")
            rates["BYN"] = {"buy": 1, "sell": 1}
            updated[bank_id] = {"id": bank_id, "name": name, "rates": rates,
                                "updatedAt": time.time_ns() // 1_000_000}
        except (OSError, ValueError, TypeError, AttributeError, ET.ParseError, IncompleteRead) as error:
            print(f"Котировки банка {bank_id} не обновлены ({type(error).__name__}).")
    return updated
