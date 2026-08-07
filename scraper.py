"""
ceresne-flat-scraper
====================

A repeatable data extraction pipeline that collects real-estate listings from
https://www.ceresne.sk/ponuka-byvania/ and exports clean structured data.

How it works
------------
The listing page is a WordPress site that loads its data through a public
JSON API:

    GET https://www.ceresne.sk/api/v1/flats?timestamp=<epoch_ms>&page=<n>

The response is a JSON object with:
    - "html":        server-rendered HTML table rows (one <tr> per flat)
    - "total":       total number of listings
    - "total_pages": how many pages to fetch
    - "per_page":    listings per page

We iterate every page, parse each <tr> with BeautifulSoup, and normalise the
fields (numbers, prices, status codes) into a clean DataFrame.

Repeated runs
-------------
The pipeline is idempotent:
  - each run scrapes the live site and writes listings_<date>.csv
  - the canonical output file listings.csv is rebuilt from the latest scrape,
    keyed on flat_id, so no duplicate rows accumulate
  - a raw JSON snapshot per run is kept in snapshots/ for auditability

Optional enrichment
-------------------
--detail visits each flat's detail page to grab the floorplan PDF link and
image URL (rate-limited). Slower; used only when requested.

Usage
-----
    python scraper.py                 # list pages only (default)
    python scraper.py --detail        # + detail page enrichment

Outputs (in the project root):
    listings.csv                  - clean structured CSV (canonical)
    listings_<date>.csv           - per-run CSV snapshot
    validation_summary.md         - data-quality checks
    snapshots/<date>_raw.json     - raw API responses merged
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent
API_URL = "https://www.ceresne.sk/api/v1/flats"
SITE_ROOT = "https://www.ceresne.sk"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

# Status code -> readable label (letters observed on the site)
STATUS_MAP = {
    "V": "Volny",        # Voľný / available
    "PR": "Predrezervovany",
    "R": "Rezervovany",
    "P": "Predany",
}

# Column indexes in each listing row's <td> cells (observed from live HTML)
COL_PHASE = 0
COL_YEAR = 4
COL_BUILDING = 6
COL_NAME = 7
COL_ORIENTATION = 8
COL_FLOOR = 9
COL_ROOMS = 10
COL_AREA_INTERIOR = 11
COL_AREA_EXTERIOR = 12
COL_AREA_TOTAL = 13
COL_PRICE_DISCOUNTED = 14
COL_PRICE_CATALOGUE = 15
COL_STATUS = 16

logger = logging.getLogger("ceresne_scraper")


def clean_text(value: str | None) -> str:
    """Collapse whitespace and strip."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", value).strip()


def parse_number(value: str) -> float | None:
    """Parse a European-formatted number: '117,97' -> 117.97, '5' -> 5.0."""
    value = clean_text(value).replace(",", ".")
    if not value or value in {"-", "."}:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def parse_price(value: str) -> float | None:
    """Parse a price like '555 100 €' or '638 365 €' -> 555100.0."""
    value = clean_text(value)
    if not value or value == "-":
        return None
    cleaned = re.sub(r"[^\d.,]", "", value).replace(",", ".")
    if not cleaned or cleaned == ".":
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


class CeresneScraper:
    def __init__(self, delay: float = 0.7, timeout: int = 30):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": DEFAULT_USER_AGENT, "Accept-Language": "sk-SK,sk;q=0.9"})
        self.delay = delay
        self.timeout = timeout
        self.rows: list[dict] = []

    # ---- HTTP helpers -------------------------------------------------
    def _get_json(self, url: str) -> dict | None:
        for attempt in range(3):
            try:
                resp = self.session.get(url, timeout=self.timeout)
                resp.raise_for_status()
                return resp.json()
            except (requests.RequestException, ValueError) as exc:
                logger.warning("Attempt %d failed for %s: %s", attempt + 1, url, exc)
                if attempt < 2:
                    time.sleep(self.delay * 3)
        return None

    def _get_html(self, url: str) -> str | None:
        for attempt in range(3):
            try:
                resp = self.session.get(url, timeout=self.timeout)
                resp.raise_for_status()
                return resp.text
            except requests.RequestException as exc:
                logger.warning("Attempt %d failed for %s: %s", attempt + 1, url, exc)
                if attempt < 2:
                    time.sleep(self.delay * 3)
        return None

    # ---- Main scrape ---------------------------------------------------
    def scrape_listings(self) -> list[dict]:
        """Fetch every page of the API and parse each listing row."""
        raw_pages: list[dict] = []
        page = 1
        total_pages = None
        while True:
            url = f"{API_URL}?timestamp={int(time.time() * 1000)}&page={page}"
            data = self._get_json(url)
            if data is None:
                logger.error("Could not fetch page %d; aborting.", page)
                break
            raw_pages.append(data)
            if total_pages is None:
                total_pages = int(data.get("total_pages", 1))
                logger.info("total=%s total_pages=%s per_page=%s", data.get("total"), total_pages, data.get("per_page"))
            self.rows.extend(self._parse_page_html(data.get("html", "")))
            logger.info("Page %d/%d -> %d rows so far", page, total_pages, len(self.rows))
            if page >= total_pages:
                break
            page += 1
            time.sleep(self.delay)

        self._save_raw_snapshot(raw_pages)
        return self.rows

    def _parse_page_html(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        parsed: list[dict] = []
        for tr in soup.find_all("tr"):
            flat_id = None
            mid = re.search(r"flat-(\d+)", tr.get("id", ""))
            if mid:
                flat_id = mid.group(1)

            url = None
            click = tr.get("x-on:click", "")
            murl = re.search(r"goToFlat\('([^']+)'", click)
            if murl:
                url = murl.group(1)

            tds = tr.find_all("td")
            if not tds:
                continue

            def td_text(idx: int) -> str:
                return clean_text(tds[idx].get_text(" ", strip=True)) if idx < len(tds) else ""

            name = td_text(COL_NAME)
            if not flat_id and not name:
                continue  # not a listing row

            status_code = td_text(COL_STATUS)
            row = {
                "flat_id": flat_id,
                "name": name,
                "phase": td_text(COL_PHASE),
                "building": td_text(COL_BUILDING),
                "floor": parse_number(td_text(COL_FLOOR)),
                "rooms": parse_number(td_text(COL_ROOMS)),
                "area_interior_m2": parse_number(td_text(COL_AREA_INTERIOR)),
                "area_exterior_m2": parse_number(td_text(COL_AREA_EXTERIOR)),
                "area_total_m2": parse_number(td_text(COL_AREA_TOTAL)),
                "price_discounted_eur": parse_price(td_text(COL_PRICE_DISCOUNTED)),
                "price_catalogue_eur": parse_price(td_text(COL_PRICE_CATALOGUE)),
                "status_code": status_code,
                "status": STATUS_MAP.get(status_code, status_code or "Unknown"),
                "completion_year": parse_number(td_text(COL_YEAR)),
                "orientation": td_text(COL_ORIENTATION),
                "url": url or "",
            }
            # price per m2 using discounted price (fallback catalogue) over total area
            price = row["price_discounted_eur"] or row["price_catalogue_eur"]
            if price and row["area_total_m2"]:
                row["price_per_m2_eur"] = round(price / row["area_total_m2"], 2)
            else:
                row["price_per_m2_eur"] = None
            parsed.append(row)
        return parsed

    # ---- Detail enrichment ---------------------------------------------
    def enrich_details(self, rows: list[dict]) -> list[dict]:
        """Visit each listing detail page for the floorplan PDF and image URL."""
        for i, row in enumerate(rows, 1):
            if not row["url"]:
                row["floorplan_url"] = ""
                row["image_url"] = ""
                continue
            page = self._get_html(row["url"])
            if page:
                dsoup = BeautifulSoup(page, "html.parser")
                row["floorplan_url"] = self._find_href(dsoup, ".pdf")
                row["image_url"] = self._find_main_image(dsoup)
            else:
                row["floorplan_url"] = ""
                row["image_url"] = ""
            if i % 25 == 0:
                logger.info("Enriched %d/%d", i, len(rows))
            time.sleep(self.delay)
        return rows

    @staticmethod
    def _find_href(soup: BeautifulSoup, needle: str) -> str:
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if needle in href.lower() and "ceresne.sk" in href:
                return href
        return ""

    @staticmethod
    def _find_main_image(soup: BeautifulSoup) -> str:
        img = soup.find("img", class_=re.compile("alignnone", re.I))
        if img and img.get("src"):
            return img["src"]
        img = soup.find("img", src=re.compile(r"/app/uploads/.+\.(webp|png|jpg|jpeg)"))
        return img["src"] if img else ""

    # ---- Output ---------------------------------------------------------
    def _save_raw_snapshot(self, pages: list[dict]) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = BASE_DIR / "snapshots" / f"{stamp}_raw.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(pages, fh, ensure_ascii=False)
        logger.info("Raw snapshot saved: %s", path.name)
        return path


def write_outputs(rows: list[dict]) -> tuple[Path, Path, Path]:
    """Write per-run CSV, canonical CSV, and validation summary."""
    if not rows:
        raise SystemExit("No rows scraped - nothing to write.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    per_run = BASE_DIR / f"listings_{stamp}.csv"
    canonical = BASE_DIR / "listings.csv"
    summary = BASE_DIR / "validation_summary.md"

    # Canonical output rebuilt from the fresh scrape -> no duplicates accumulate
    seen: set[str] = set()
    deduped: list[dict] = []
    for row in rows:
        key = str(row["flat_id"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)

    # Sort by flat_id for a stable, diffable file
    deduped.sort(key=lambda r: int(r["flat_id"]) if r["flat_id"].isdigit() else 10**12)

    fieldnames = [
        "flat_id", "name", "phase", "building", "floor", "rooms",
        "area_interior_m2", "area_exterior_m2", "area_total_m2",
        "price_discounted_eur", "price_catalogue_eur", "price_per_m2_eur",
        "status", "completion_year", "orientation", "url",
        "floorplan_url", "image_url",
    ]

    for path in (per_run, canonical):
        with open(path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(deduped)

    write_validation_summary(summary, deduped)
    logger.info("Wrote %s (%d rows)", canonical.name, len(deduped))
    return per_run, canonical, summary


def write_validation_summary(path: Path, rows: list[dict]) -> None:
    n = len(rows)
    missing_price = sum(1 for r in rows if r["price_discounted_eur"] is None and r["price_catalogue_eur"] is None)
    ids = [r["flat_id"] for r in rows if r["flat_id"]]
    dup_ids = len(ids) - len(set(ids))
    urls = [r["url"] for r in rows if r["url"]]
    dup_urls = len(urls) - len(set(urls))
    status_counts: dict[str, int] = {}
    for r in rows:
        status_counts[r["status"]] = status_counts.get(r["status"], 0) + 1
    phases: dict[str, int] = {}
    for r in rows:
        p = r["phase"] or "Unknown"
        phases[p] = phases.get(p, 0) + 1

    lines = [
        "# Scraper validation summary",
        "",
        f"- Date of run: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- Total listings scraped: {n}",
        f"- Listings missing a price (both discounted and catalogue): {missing_price}",
        f"- Duplicate flat IDs: {dup_ids}",
        f"- Duplicate URLs: {dup_urls}",
        "",
        "## Listings by availability status",
    ]
    for status, count in sorted(status_counts.items(), key=lambda kv: -kv[1]):
        lines.append(f"- {status}: {count}")
    lines.append("")
    lines.append("## Listings by project phase")
    for phase, count in sorted(phases.items(), key=lambda kv: -kv[1]):
        lines.append(f"- {phase}: {count}")
    lines.append("")
    lines.append("## Sample listing (first row)")
    if rows:
        sample = rows[0]
        for k, v in sample.items():
            lines.append(f"- {k}: {v}")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Scrape ceresne.sk flat listings.")
    parser.add_argument("--detail", action="store_true", help="Also visit detail pages for floorplan/image URLs")
    parser.add_argument("--delay", type=float, default=0.7, help="Seconds between requests (default 0.7)")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    scraper = CeresneScraper(delay=args.delay)
    rows = scraper.scrape_listings()
    if args.detail:
        rows = scraper.enrich_details(rows)

    per_run, canonical, summary = write_outputs(rows)
    print(f"\nDone. Rows: {len(rows)}")
    print(f"  per-run CSV : {per_run}")
    print(f"  canonical   : {canonical}")
    print(f"  validation  : {summary}")


if __name__ == "__main__":
    main()
