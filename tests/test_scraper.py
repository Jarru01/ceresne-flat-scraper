"""
Basic unit tests for the scraper's parsing and writing helpers.

Run from the project root:
    python -m pytest tests -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scraper import CeresneScraper, parse_number, parse_price  # noqa: E402

ROW_HTML = """
<tr x-on:click="goToFlat('https://www.ceresne.sk/ponuka-bytov/byt/v185_5/', event)"
    id="flat-113989" class="tw-h-14">
  <td>Plaza</td>
  <td>5</td>
  <td>117,97</td>
  <td>555 100 €</td>
  <td>2029</td>
  <td></td>
  <td>V</td>
  <td>V186</td>
  <td>SZ</td>
  <td>18.</td>
  <td>5</td>
  <td>105,45</td>
  <td>12,52</td>
  <td>117,97</td>
  <td>555 100 €</td>
  <td>638 365 €</td>
  <td>V</td>
  <td></td>
</tr>
"""


def test_parse_number():
    assert parse_number("117,97") == 117.97
    assert parse_number("5") == 5.0
    assert parse_number("") is None
    assert parse_number("-") is None


def test_parse_price():
    assert parse_price("555 100 €") == 555100.0
    assert parse_price("638 365 €") == 638365.0
    assert parse_price("-") is None
    assert parse_price("") is None


def test_parse_page_row_fields():
    scraper = CeresneScraper()
    rows = scraper._parse_page_html(ROW_HTML)
    assert len(rows) == 1
    row = rows[0]
    assert row["flat_id"] == "113989"
    assert row["name"] == "V186"
    assert row["phase"] == "Plaza"
    assert row["building"] == "V"
    assert row["floor"] == 18.0
    assert row["rooms"] == 5.0
    assert row["area_interior_m2"] == 105.45
    assert row["area_exterior_m2"] == 12.52
    assert row["area_total_m2"] == 117.97
    assert row["price_discounted_eur"] == 555100.0
    assert row["price_catalogue_eur"] == 638365.0
    assert row["price_per_m2_eur"] == round(555100.0 / 117.97, 2)
    assert row["status_code"] == "V"
    assert row["status"] == "Volny"
    assert row["completion_year"] == 2029.0
    assert row["orientation"] == "SZ"
    assert row["url"] == "https://www.ceresne.sk/ponuka-bytov/byt/v185_5/"


def test_parse_page_row_sold_no_url():
    # Sold units have no price and no URL on the site
    html = ROW_HTML.replace("goToFlat('https://www.ceresne.sk/ponuka-bytov/byt/v185_5/', event)", "")
    html = html.replace("<td>555 100 €</td>", "<td>-</td>").replace("<td>638 365 €</td>", "<td>-</td>")
    html = html.replace("<td>V</td>", "<td>P</td>")  # careful: two status V tds exist
    scraper = CeresneScraper()
    rows = scraper._parse_page_html(html)
    assert len(rows) == 1
    assert rows[0]["url"] == ""
    assert rows[0]["status"] == "Predany"
