# ceresne-flat-scraper

Collects the flat listings from [ceresne.sk](https://www.ceresne.sk/ponuka-byvania/),
a residential development project, into a CSV, with a small Streamlit app to
browse the result.

## How it works

The listing page looks static, but it loads its data from a JSON API
(`https://www.ceresne.sk/api/v1/flats`) that returns HTML table rows inside a
JSON envelope, one page at a time. The scraper calls that API directly instead
of rendering the page:

1. Fetches every page, using `total_pages` from the first response.
2. Parses each `<tr>` with BeautifulSoup into typed fields: phase, building,
   unit, orientation, floor, rooms, interior/exterior/total area, discounted
   and catalogue price, completion year, status and the detail-page URL.
3. Adds price per m² (discounted price / total area) where both are known, and
   turns status codes (`V`, `PR`, `R`, `P`) into labels (Voľný, Predrezervovaný,
   Rezervovaný, Predaný).
4. With `--detail`, also visits each available unit's page for the floorplan
   PDF and main image URLs, with a delay between requests.
5. Writes `listings.csv`, a dated copy of it, the raw API responses in
   `snapshots/`, and a short data check in `validation_summary.md`.

Rows are keyed on `flat_id` and de-duplicated, which matters here: the same
sold unit sometimes shows up on two neighbouring pages of the API. Each request
is tried up to three times with a pause in between. Sold units have no price or
detail page on the site, so those fields are empty for them.

## Run

```bash
pip install -r requirements.txt

python scraper.py             # listings only (fast)
python scraper.py --detail    # also floorplan and image URLs
python -m pytest tests -q     # parser tests

streamlit run viewer/app.py   # browse the results
```

## Files

| Path | Contents |
|---|---|
| `scraper.py` | The scraper |
| `listings.csv` | Output of the last run (committed snapshot: 567 listings) |
| `validation_summary.md` | Listing count, missing prices, duplicate IDs and URLs, counts by status and phase |
| `tests/test_scraper.py` | Parser unit tests |
| `viewer/app.py` | Streamlit viewer |

Each run also writes `listings_<date>.csv` and `snapshots/<date>_raw.json`;
those aren't committed.
