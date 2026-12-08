import json
import math
import os
import re
import socket
import sys
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from http.client import IncompleteRead
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from bank_feeds import configured_feeds, bank_updates


DESTINATION = Path(__file__).parent / "public" / "index.html"
CURRENCIES = ("USD", "EUR", "RUB")
SIDES = ("buy", "sell")
FETCH_TIMEOUT = 40
RETRY_DELAYS = (3, 10)


class ConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class TableLayout:
    table_class: str
    currency_attr: str
    side_attr: str
    bank_attr: str
    row_attr: str
    row_value: str

    @classmethod
    def from_env(cls):
        try:
            attributes = json.loads(os.environ["BANK_RATES_LAYOUT"])
            if not isinstance(attributes, dict) or not all(isinstance(value, str) and value.strip()
                                                            for value in attributes.values()):
                raise ValueError
            return cls(**attributes)
        except (KeyError, TypeError, ValueError):
            raise ConfigurationError("Проверьте настройку BANK_RATES_LAYOUT.") from None


def feed_url():
    url = os.environ.get("BANK_RATES_URL", "")
    try:
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.hostname and url == url.strip():
            return url
    except ValueError:
        pass
    raise ConfigurationError("Для BANK_RATES_URL требуется полный HTTPS-адрес.")


def quote(text):
    match = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*\*?", text.strip())
    if match:
        value = float(match[1].replace(",", "."))
        if math.isfinite(value) and value > 0:
            return value
    return None


class MinskTable(HTMLParser):
    def __init__(self, layout):
        super().__init__()
        self.layout = layout
        self.depth = 0
        self.complete = False
        self.in_head = False
        self.headings = []
        self.columns = []
        self.bank_id = None
        self.name = None
        self.cell = None
        self.cells = []
        self.banks = {}

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "table":
            classes = attrs.get("class", "").split()
            if self.depth or self.layout.table_class in classes:
                self.depth += 1
            return
        # Branch-level tables are nested inside the city-level table.
        if self.depth != 1:
            return
        if tag == "thead":
            self.in_head = True
        elif self.in_head:
            if tag == "th" and attrs.get("colspan") == "2":
                self.cell = []
            if self.layout.currency_attr in attrs:
                self.columns.append((attrs[self.layout.currency_attr].upper(), attrs.get(self.layout.side_attr)))
        elif tag == "tr":
            self.bank_id = (attrs.get(self.layout.bank_attr)
                            if attrs.get(self.layout.row_attr) == self.layout.row_value else None)
            self.cells = []
            self.name = None
            self.cell = None
        elif self.bank_id:
            if tag == "td":
                self.cell = []
            elif tag == "img" and not self.cells and not self.name:
                self.name = attrs.get("alt")

    def handle_data(self, data):
        if self.depth == 1 and self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == "table":
            if self.depth:
                self.depth -= 1
                if self.depth == 0:
                    self.complete = True
            return
        if self.depth != 1:
            return
        if tag == "thead":
            self.in_head = False
        elif tag in ("td", "th") and self.cell is not None:
            text = " ".join("".join(self.cell).split())
            if self.in_head:
                self.headings.append(text.replace(" ", "").upper())
            elif self.bank_id:
                self.cells.append(text)
            self.cell = None
        elif tag == "tr" and self.bank_id:
            self.finish_bank()
            self.bank_id = None

    def finish_bank(self):
        if len(self.cells) < 7:
            return
        name = (self.name or self.cells[0]).strip()
        values = [quote(cell) for cell in self.cells[1:7]]
        if not name or None in values:
            return
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", self.bank_id):
            raise ValueError("Некорректный идентификатор банка")
        if self.bank_id in self.banks:
            raise ValueError("Повторяется идентификатор банка")
        rates = {"BYN": {"buy": 1, "sell": 1}}
        for index, currency in enumerate(CURRENCIES):
            units = 100 if currency == "RUB" else 1
            rates[currency] = {side: values[2 * index + offset] / units for offset, side in enumerate(SIDES)}
        self.banks[self.bank_id] = {"id": self.bank_id, "name": name, "rates": rates}


def parse_rates(html, layout):
    table = MinskTable(layout)
    table.feed(html)
    table.close()
    expected_columns = [(currency, side) for currency in CURRENCIES for side in SIDES]
    if not table.complete or table.depth or not table.banks:
        raise ValueError("Не получена полная таблица с банковскими курсами")
    if table.columns != expected_columns or table.headings != ["USD", "EUR", "RUB100"]:
        raise ValueError("Изменились порядок колонок или единицы котировок")
    return {"updatedAt": time.time_ns() // 1_000_000, "banks": list(table.banks.values())}


def transient_network_error(error):
    if isinstance(error, HTTPError):
        return error.code == 429 or 500 <= error.code < 600
    if isinstance(error, URLError):
        error = error.reason
    if isinstance(error, socket.gaierror):
        return error.errno == socket.EAI_AGAIN
    return isinstance(error, (TimeoutError, ConnectionError, IncompleteRead))


def fetch_table(request, fetch, sleep):
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            with fetch(request, timeout=FETCH_TIMEOUT) as response:
                return response.read()
        except (OSError, IncompleteRead) as error:
            if isinstance(error, HTTPError):
                error.close()
            if attempt == len(RETRY_DELAYS) or not transient_network_error(error):
                raise
            sleep(RETRY_DELAYS[attempt])


def update(destination=DESTINATION, fetch=urlopen, sleep=time.sleep):
    url = feed_url()
    layout = TableLayout.from_env()
    extra_feeds = configured_feeds()
    request = Request(url, headers={
        "User-Agent": "exrate.magicalpoof.by/1.0 (+https://exrate.magicalpoof.by/)",
        "Accept": "text/html",
    })
    try:
        html = fetch_table(request, fetch, sleep)
        snapshot = parse_rates(html.decode("utf-8-sig"), layout)
    except (OSError, ValueError, IncompleteRead) as error:
        extra_banks = bank_updates(extra_feeds, fetch)
        if not extra_banks or not destination.is_file():
            raise
        snapshot = json.loads(destination.read_bytes())
        print(f"Основная таблица недоступна ({type(error).__name__}). Сохранены курсы остальных банков.")
    else:
        extra_banks = bank_updates(extra_feeds, fetch)
    if extra_banks:
        banks = {bank["id"]: bank for bank in snapshot["banks"]}
        banks.update(extra_banks)
        snapshot["banks"] = list(banks.values())
    # Replace the previous file only after the entire response has been validated and written.
    temp = NamedTemporaryFile(dir=destination.parent, delete=False, mode="w", encoding="utf-8", newline="\n")
    pending = Path(temp.name)
    try:
        with temp:
            # Pages can also serve the index as HTML when accessed directly at the origin.
            payload = json.dumps(snapshot, ensure_ascii=False, indent=2, allow_nan=False)
            temp.write(payload.replace("<", r"\u003c") + "\n")
        pending.chmod(0o644)
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)
    return snapshot


def main():
    try:
        snapshot = update()
    except ConfigurationError as error:
        print(error, file=sys.stderr)
        return 1
    except HTTPError as error:
        print(f"Не удалось получить таблицу (HTTP {error.code}).", file=sys.stderr)
        return 1
    except Exception as error:
        # Network exceptions can include a request URL or a redirected URL.
        print(f"Обновление не выполнено ({type(error).__name__}).", file=sys.stderr)
        return 1
    print(f"Обновлены курсы банков: {len(snapshot['banks'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
