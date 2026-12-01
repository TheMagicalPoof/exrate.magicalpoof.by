import io
import json
import math
import tempfile
import unittest
from pathlib import Path

from update_rates import DESTINATION, parse_rates, update


def bank(identifier="alfabank", *, kind="default", quotes=("2,99*", "3", "3,285", "3.305", "3.4752", "3.665")):
    cells = "".join(f"<td><span>{value}</span></td>" for value in quotes)
    return (f'<tr data-row-type="{kind}" data-bank-sef-alias="{identifier}">'
            f'<td><img alt="Альфа Банк">Альфа Банк</td>{cells}</tr>')


def page(rows):
    headers = "".join(f'<th colspan="2">{label}</th>' for label in ("USD", "EUR", "RUB <span>100</span>"))
    columns = "".join(f'<th><span data-autosort-currency="{currency}" data-autosort-type="{side}"></span></th>'
                      for currency in ("usd", "eur", "rub") for side in ("buy", "sell"))
    return (f'<table class="currencies-courses currencies-courses--bordered"><thead><tr>{headers}</tr>'
            f'<tr>{columns}</tr></thead><tbody>{rows}</tbody></table>')


class FeedTests(unittest.TestCase):
    def test_published_json_has_the_extension_contract(self):
        snapshot = json.loads(DESTINATION.read_bytes())
        self.assertIsInstance(snapshot["updatedAt"], int)
        self.assertGreater(snapshot["updatedAt"], 1_000_000_000_000)
        banks = snapshot["banks"]
        self.assertTrue(banks)
        self.assertEqual(len(banks), len({bank["id"] for bank in banks}))
        for bank in banks:
            self.assertTrue(bank["id"].strip() and bank["name"].strip())
            self.assertEqual(bank["rates"]["BYN"], {"buy": 1, "sell": 1})
            for currency in ("USD", "EUR", "RUB"):
                for side in ("buy", "sell"):
                    value = bank["rates"][currency][side]
                    self.assertTrue(math.isfinite(value) and value > 0)

    def test_normalizes_source_values_and_excludes_ads_incomplete_and_branch_rows(self):
        branches = "<tr><td><table>" + bank("branch") + "</table></td></tr>"
        snapshot = parse_rates(page(bank(kind="ad") + branches + bank("incomplete", quotes=["—"] * 6) + bank()))
        self.assertIsInstance(snapshot["updatedAt"], int)
        self.assertEqual(snapshot["banks"], [{
            "id": "alfabank", "name": "Альфа Банк",
            "rates": {"BYN": {"buy": 1, "sell": 1}, "USD": {"buy": 2.99, "sell": 3},
                      "EUR": {"buy": 3.285, "sell": 3.305}, "RUB": {"buy": 3.4752 / 100, "sell": 3.665 / 100}},
        }])

    def test_rejects_bad_tables_instead_of_overwriting_existing_data(self):
        valid = page(bank())
        invalid = ("<html>Недоступно</html>", page(bank() + bank()), valid.replace("</table>", ""),
                   valid.replace("2,99*", "2.99–3.01"), valid.replace("100", "10"),
                   valid.replace('data-autosort-type="buy"', 'data-autosort-type="sell"'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rates.json"
            first = update(path, fetch=lambda *args, **kwargs: io.BytesIO(valid.encode()))
            self.assertEqual(json.loads(path.read_bytes()), first)
            for html in invalid:
                with self.subTest(html=html):
                    with self.assertRaises(ValueError):
                        update(path, fetch=lambda *args, **kwargs: io.BytesIO(html.encode()))
                    self.assertEqual(json.loads(path.read_bytes()), first)
            def unavailable(*args, **kwargs):
                raise TimeoutError()
            with self.assertRaises(TimeoutError):
                update(path, fetch=unavailable)
            self.assertEqual(json.loads(path.read_bytes()), first)


if __name__ == "__main__":
    unittest.main()
