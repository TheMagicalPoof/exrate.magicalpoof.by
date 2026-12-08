import io
import json
import math
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from dataclasses import asdict
from pathlib import Path
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError, URLError

from bank_feeds import belarusbank_rates, rrb_rates
import update_rates
from update_rates import DESTINATION, ConfigurationError, TableLayout, parse_rates, update


LAYOUT = TableLayout(table_class="quotes", currency_attr="data-currency", side_attr="data-side",
                     bank_attr="data-bank", row_attr="data-kind", row_value="bank")


def bank(identifier="test-bank", *, kind="bank", quotes=("2,99*", "3", "3,285", "3.305", "3.4752", "3.665")):
    cells = "".join(f"<td><span>{value}</span></td>" for value in quotes)
    return (f'<tr data-kind="{kind}" data-bank="{identifier}">'
            f'<td><img alt="Тестовый банк">Тестовый банк</td>{cells}</tr>')


def page(rows):
    headers = "".join(f'<th colspan="2">{label}</th>' for label in ("USD", "EUR", "RUB <span>100</span>"))
    columns = "".join(f'<th><span data-currency="{currency}" data-side="{side}"></span></th>'
                      for currency in ("usd", "eur", "rub") for side in ("buy", "sell"))
    return (f'<table class="quotes"><thead><tr>{headers}</tr>'
            f'<tr>{columns}</tr></thead><tbody>{rows}</tbody></table>')


class FeedTests(unittest.TestCase):
    def setUp(self):
        variables = patch.dict(os.environ, {"BANK_RATES_URL": "https://example.invalid/table",
                                            "BANK_RATES_LAYOUT": json.dumps(asdict(LAYOUT))})
        variables.start()
        self.addCleanup(variables.stop)

    def test_published_json_has_the_extension_contract(self):
        snapshot = json.loads(DESTINATION.read_bytes())
        self.assertEqual(DESTINATION.name, "index.html")
        self.assertFalse(DESTINATION.with_name("rates.json").exists())
        self.assertEqual(set(snapshot), {"updatedAt", "banks"})
        self.assertIsInstance(snapshot["updatedAt"], int)
        self.assertGreater(snapshot["updatedAt"], 1_000_000_000_000)
        banks = snapshot["banks"]
        self.assertTrue(banks)
        self.assertEqual(len(banks), len({bank["id"] for bank in banks}))
        for bank in banks:
            self.assertEqual(set(bank) - {"updatedAt"}, {"id", "name", "rates"})
            if "updatedAt" in bank:
                self.assertIsInstance(bank["updatedAt"], int)
                self.assertGreater(bank["updatedAt"], 1_000_000_000_000)
            self.assertRegex(bank["id"], r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
            self.assertTrue(bank["id"].strip() and bank["name"].strip())
            self.assertEqual(bank["rates"]["BYN"], {"buy": 1, "sell": 1})
            self.assertTrue({"USD", "EUR", "RUB"} <= bank["rates"].keys())
            for currency, quote in bank["rates"].items():
                self.assertRegex(currency, r"^[A-Z]{3}$")
                for value in (quote["buy"], quote["sell"]):
                    self.assertTrue(math.isfinite(value) and value > 0)

    def test_normalizes_source_values_and_excludes_ads_incomplete_and_branch_rows(self):
        branches = "<tr><td><table>" + bank("branch") + "</table></td></tr>"
        snapshot = parse_rates(page(bank(kind="ad") + branches + bank("incomplete", quotes=["—"] * 6) + bank()), LAYOUT)
        self.assertIsInstance(snapshot["updatedAt"], int)
        self.assertEqual(snapshot["banks"], [{
            "id": "test-bank", "name": "Тестовый банк",
            "rates": {"BYN": {"buy": 1, "sell": 1}, "USD": {"buy": 2.99, "sell": 3},
                      "EUR": {"buy": 3.285, "sell": 3.305}, "RUB": {"buy": 3.4752 / 100, "sell": 3.665 / 100}},
        }])

    def test_rejects_bad_tables_instead_of_overwriting_existing_data(self):
        valid = page(bank())
        invalid = ("<html>Недоступно</html>", page(bank() + bank()), valid.replace("</table>", ""),
                   valid.replace("2,99*", "2.99–3.01"), valid.replace("100", "10"),
                   valid.replace('data-side="buy"', 'data-side="sell"'), page(bank("https://example.invalid")))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            first = update(path, fetch=lambda *args, **kwargs: io.BytesIO(valid.encode()))
            self.assertEqual(json.loads(path.read_bytes()), first)
            for html in invalid:
                with self.subTest(html=html):
                    fetch = Mock(return_value=io.BytesIO(html.encode()))
                    sleep = Mock()
                    with self.assertRaises(ValueError):
                        update(path, fetch=fetch, sleep=sleep)
                    fetch.assert_called_once()
                    sleep.assert_not_called()
                    self.assertEqual(json.loads(path.read_bytes()), first)
            unavailable = Mock(side_effect=TimeoutError())
            sleep = Mock()
            with self.assertRaises(TimeoutError):
                update(path, fetch=unavailable, sleep=sleep)
            self.assertEqual(unavailable.call_count, 3)
            self.assertEqual(sleep.call_count, 2)
            self.assertEqual(json.loads(path.read_bytes()), first)

    def test_transient_network_failures_retry_and_then_publish(self):
        response = io.BytesIO(page(bank()).encode())
        fetch = Mock(side_effect=[URLError(ConnectionResetError()), HTTPError("", 503, "", {}, None), response])
        sleep = Mock()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            snapshot = update(path, fetch=fetch, sleep=sleep)
            self.assertEqual(json.loads(path.read_bytes()), snapshot)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(delay) for delay in update_rates.RETRY_DELAYS])
        self.assertLess(fetch.call_count * update_rates.FETCH_TIMEOUT + sum(update_rates.RETRY_DELAYS), 300)

    def test_retries_http_429_but_not_404(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            fetch = Mock(side_effect=[HTTPError("", code, "", {}, None) for code in (429, 404)])
            sleep = Mock()
            with self.assertRaises(HTTPError) as caught:
                update(path, fetch=fetch, sleep=sleep)
            self.assertEqual(caught.exception.code, 404)
            self.assertEqual(fetch.call_count, 2)
            sleep.assert_called_once()
            self.assertFalse(path.exists())

    def test_index_preserves_literal_markup_in_bank_names_as_json_text(self):
        table = page(bank()).replace('alt="Тестовый банк"', 'alt="Банк &lt;А&gt;"')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            update(path, fetch=lambda *args, **kwargs: io.BytesIO(table.encode()))
            self.assertNotIn("<", path.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(path.read_bytes())["banks"][0]["name"], "Банк <А>")

    def test_supplemental_quotes_use_city_cash_rates_per_currency_unit(self):
        branches = [{"name": "Минск", "CNY_in": "4.5", "CNY_out": "4.8", "PLN_in": "7", "PLN_out": "7.5"},
                    {"name": "Минск", "CNY_in": "4.4", "CNY_out": "4.6", "PLN_in": "0", "PLN_out": "0"},
                    {"name": "Брест", "CNY_in": "4", "CNY_out": "5"}]
        rates = belarusbank_rates(json.dumps(branches))
        self.assertAlmostEqual(rates["CNY"]["buy"], .44)
        self.assertEqual(rates["CNY"]["sell"], .48)
        self.assertEqual(rates["PLN"], {"buy": .7, "sell": .75})
        xml = '<currency><filials><filial><city>Минск</city><rates>' \
            '<value iso="PLN" buy="7" sell="7.5" scale="10"/>' \
            '<value iso="CNY" buy="5" sell="4" scale="10"/>' \
            '</rates></filial></filials></currency>'
        self.assertEqual(rrb_rates(xml), {"PLN": {"buy": .7, "sell": .75}})

    def test_a_supplement_can_update_one_bank_when_the_primary_table_is_unavailable(self):
        row = {"name": "Минск", "USD_in": "3", "USD_out": "3.1", "EUR_in": "3.2", "EUR_out": "3.3",
               "RUB_in": "3.2", "RUB_out": "3.6", "PLN_in": "7", "PLN_out": "7.5"}
        url = "https://example.invalid/bank"

        def fetch(request, timeout):
            if request.full_url == url:
                return io.BytesIO(json.dumps([row]).encode())
            raise TimeoutError()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            previous = update(path, fetch=lambda *a, **k: io.BytesIO(page(bank()).encode()))
            with patch.dict(os.environ, {"BANK_EXTRA_FEEDS": json.dumps({"belarusbank": url})}):
                current = update(path, fetch=fetch, sleep=lambda _: None)
            self.assertEqual(current["updatedAt"], previous["updatedAt"])
            self.assertEqual(current["banks"][0], previous["banks"][0])
            self.assertEqual(current["banks"][1]["rates"]["PLN"], {"buy": .7, "sell": .75})
            self.assertGreaterEqual(current["banks"][1]["updatedAt"], current["updatedAt"])
            self.assertEqual(json.loads(path.read_bytes()), current)

    def test_requires_layout_and_https_url_before_any_network_request(self):
        cases = [("BANK_RATES_LAYOUT", ""), ("BANK_RATES_LAYOUT", "{}"), ("BANK_RATES_URL", ""),
                 ("BANK_RATES_URL", "http://example.invalid/table")]
        for key, value in cases:
            with self.subTest(key=key, value=value), patch.dict(os.environ, {key: value}):
                with self.assertRaises(ConfigurationError):
                    update(fetch=lambda *a, **k: self.fail("Unexpected request"))

    def test_request_uses_configured_url_and_layout(self):
        variables = {
            "BANK_RATES_URL": "https://example.invalid/another-table",
            "BANK_RATES_LAYOUT": json.dumps({**asdict(LAYOUT), "table_class": "different"}),
        }
        html = page(bank()).replace('class="quotes"', 'class="different"')

        def fetch(request, timeout):
            self.assertEqual(request.full_url, variables["BANK_RATES_URL"])
            return io.BytesIO(html.encode())

        with patch.dict(os.environ, variables), tempfile.TemporaryDirectory() as directory:
            snapshot = update(Path(directory) / "index.html", fetch=fetch)
        self.assertEqual(snapshot["banks"][0]["id"], "test-bank")

    def test_url_and_network_exception_details_do_not_reach_stderr(self):
        url = "https://example.invalid/table?private=value"
        for error in (HTTPError(url, 503, url, {}, None), URLError(url), ValueError(url)):
            output = io.StringIO()
            with patch.object(update_rates, "update", side_effect=error), redirect_stderr(output):
                self.assertEqual(update_rates.main(), 1)
            self.assertNotIn("example.invalid", output.getvalue())
            self.assertNotIn("private=value", output.getvalue())
            if isinstance(error, HTTPError):
                self.assertIn("503", output.getvalue())


if __name__ == "__main__":
    unittest.main()
