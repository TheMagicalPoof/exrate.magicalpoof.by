import json
import math
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen


SOURCE = "https://myfin.by/currency/minsk"
DESTINATION = Path(__file__).parent / "public" / "rates.json"
CURRENCIES = ("USD", "EUR", "RUB")
SIDES = ("buy", "sell")


def quote(text):
    match = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*\*?", text.strip())
    if match:
        value = float(match[1].replace(",", "."))
        if math.isfinite(value) and value > 0:
            return value
    return None


class MinskTable(HTMLParser):
    def __init__(self):
        super().__init__()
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
            if self.depth or "currencies-courses--bordered" in classes:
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
            if "data-autosort-currency" in attrs:
                self.columns.append((attrs["data-autosort-currency"].upper(), attrs.get("data-autosort-type")))
        elif tag == "tr":
            self.bank_id = attrs.get("data-bank-sef-alias") if attrs.get("data-row-type") == "default" else None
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
        if self.bank_id in self.banks:
            raise ValueError(f"Повторяется идентификатор банка {self.bank_id}")
        rates = {"BYN": {"buy": 1, "sell": 1}}
        for index, currency in enumerate(CURRENCIES):
            units = 100 if currency == "RUB" else 1
            rates[currency] = {side: values[2 * index + offset] / units for offset, side in enumerate(SIDES)}
        self.banks[self.bank_id] = {"id": self.bank_id, "name": name, "rates": rates}


def parse_rates(html):
    table = MinskTable()
    table.feed(html)
    table.close()
    expected_columns = [(currency, side) for currency in CURRENCIES for side in SIDES]
    if not table.complete or table.depth or not table.banks:
        raise ValueError("Myfin не вернул полную таблицу с банковскими курсами")
    if table.columns != expected_columns or table.headings != ["USD", "EUR", "RUB100"]:
        raise ValueError("Изменились порядок колонок или единицы котировок Myfin")
    return {"updatedAt": time.time_ns() // 1_000_000, "banks": list(table.banks.values())}


def update(destination=DESTINATION, fetch=urlopen):
    request = Request(SOURCE, headers={
        "User-Agent": "exrate.magicalpoof.by/1.0 (+https://exrate.magicalpoof.by/)",
        "Accept": "text/html",
    })
    with fetch(request, timeout=30) as response:
        snapshot = parse_rates(response.read().decode("utf-8-sig"))
    # Replace the previous file only after the entire response has been validated and written.
    temp = NamedTemporaryFile(dir=destination.parent, delete=False, mode="w", encoding="utf-8", newline="\n")
    pending = Path(temp.name)
    try:
        with temp:
            json.dump(snapshot, temp, ensure_ascii=False, indent=2, allow_nan=False)
            temp.write("\n")
        pending.chmod(0o644)
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)
    return snapshot


if __name__ == "__main__":
    snapshot = update()
    print(f"Обновлены курсы банков: {len(snapshot['banks'])}")
