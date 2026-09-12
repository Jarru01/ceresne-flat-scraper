# ceresne-flat-scraper

A repeatable data extraction pipeline that collects real-estate listings from
https://www.ceresne.sk/ponuka-byvania/ and exports clean structured data, plus
an optional Streamlit viewer for the results.

## Project structure

```
.
├── scraper.py                       # main scraping pipeline
├── listings.csv                     # clean structured output (canonical)
├── listings_<date>.csv              # per-run snapshot
├── validation_summary.md            # data-quality checks per run
├── snapshots/<date>_raw.json        # raw API responses (auditability)
├── tests/test_scraper.py            # unit tests for parsing
└── viewer/
    └── app.py                       # optional Streamlit viewer
```

`listings.csv` is a committed point-in-time snapshot; every run regenerates it
from the live API.

## How it works

The listing page is a WordPress site that loads its data through a **public JSON
API** (`https://www.ceresne.sk/api/v1/flats`). Inspecting the page and the
site's own JavaScript showed:

- The API returns server-rendered HTML table rows inside a JSON envelope,
  paginated (hundreds of listings across multiple pages).
- Each row exposes: phase, building, unit name, orientation, floor, rooms,
  interior/exterior/total area (m²), discounted price, catalogue price,
  completion year, availability status, and a detail-page URL.

The scraper:

1. Iterates every page of the public API (respecting `total_pages`).
2. Parses each `<tr>` with BeautifulSoup into typed, normalised fields.
3. Computes **price per m²** (discounted price / total area) when derivable.
4. Maps status codes (`V`/`PR`/`R`/`P`) to readable labels
   (Voľný/Predrezervovaný/Rezervovaný/Predaný).
5. With `--detail`, visits each available unit's detail page to also capture the
   floorplan PDF URL and the main image URL (rate-limited).
6. Writes a clean CSV, keeps a raw JSON snapshot per run, and produces a
   validation summary.

## Run

```
pip install -r requirements.txt

python scraper.py                   # list pages only (fast)
python scraper.py --detail          # also fetch floorplan + image URLs
python -m pytest tests -q           # run the unit tests
```

### View the results

```
streamlit run viewer/app.py
```

## Features

- **All listings scraped:** every page of the public API is fetched.
- **Clean CSV output:** `listings.csv`.
- **Missing values handled gracefully:** blank cells become empty/`None`, never
  break the run.
- **No duplicated rows on repeated runs:** output is keyed on `flat_id` and
  de-duplicated before writing; re-running does not accumulate duplicates.
- **Does not crash when run again:** requests have retry-with-backoff; a run
  always starts fresh from the live API.
- **Basic validation** in `validation_summary.md`: total listings, missing-price
  count, duplicate ID/URL count, listings by status, listings by phase.

## Validation summary (latest run)

- Total listings scraped: ~567 (the site is live and counts shift between runs)
- Listings missing a price: sold units do not publish prices on the site
- Duplicate flat IDs after de-dup: 0
- Duplicate URLs: 0
- Breakdown by status: Predaný (sold), Voľný (available), Rezervovaný, Predrezervovaný

## Observations

- Sold (`Predaný`) units legitimately have no price or detail URL published on
  the site, so those fields are empty for them.
- The same sold unit can appear on two adjacent pages of the API response
  (pagination overlap); the pipeline de-duplicates by `flat_id`.

## Monitoring (if run daily)

If this pipeline ran daily, a small monitoring layer could be added on top of the
existing outputs. The design builds on the pieces already in place:

- **Change detection:** the pipeline already keeps a raw JSON snapshot per run and
  a canonical `listings.csv` keyed by `flat_id`. A daily job would compare the new
  run against the previous snapshot to report:
  - newly listed units (present now, absent before),
  - newly sold / reserved units (status change, e.g. `Volny -> Rezervovany`),
  - price changes on existing units (discounted or catalogue price differs).
- **Alerting:** notify when the total listing count drops sharply (possible site
  change or blocked requests), when the number of `Volny` units changes
  unexpectedly, or when a scrape produces far fewer rows than expected.
- **Scheduling:** run once per day (e.g. a Windows Task Scheduler entry calling
  `python scraper.py --detail`, or a cron job on Linux) and archive each run's
  CSV/JSON by date.
- **History:** keep snapshots in a simple `snapshots/` folder (already done) or
  insert each run into a small SQLite table to query trends over time.
- **Health:** the script already retries failed requests with backoff; a monitor
  would additionally flag runs that returned no pages at all.
