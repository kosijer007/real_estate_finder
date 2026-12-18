# Halo Oglasi Belgrade Rental Scraper & Freshness Tracker

A Python scraper, incremental syncer, and listing-freshness verifier for Belgrade apartment rentals on [Halo Oglasi](https://www.halooglasi.com/nekretnine/izdavanje-stanova/beograd), backed by SQLite.

## Architecture & Engineering Highlights

- **Tier-Boundary Incremental Sync (`O(log P)`):** Halo Oglasi orders search pages across `Premium`, `Top`, and `Standard` tiers. Instead of linearly scanning every page on each sync, `HaloOglasiScraper.find_tier_boundaries()` uses exponential probing + binary search to locate tier boundaries in `O(log P)` requests, then scans each tier only until it catches up with known listings.
- **Heartbeat Freshness Verifier & Soft Deletes:** `run_heartbeat()` picks the stalest active listings (`ORDER BY last_checked_at ASC`), parses the embedded `QuidditaEnvironment.CurrentClassified` JSON on detail pages, enriches missing metadata (`heating_type`, `furnishing`), records price changes in `price_history`, and soft-deletes removed ads (`is_active = 0`).
- **Clean Data Normalization:** Handles Serbian number formatting (`1.200 €`, `53,5 m²`), strips `m2`/`m²` units before numeric extraction, converts Roman numeral floors (`VIII/9`, `PR/5`, `SU/3`) into structured `(floor, total_floors)` integers, and canonicalizes URLs by stripping tier query parameters (`?kid=...`).
- **Transactional SQLite (WAL Mode):** Uses `PRAGMA journal_mode=WAL`, foreign-key constraints, indexed queries, and per-page commits so interrupted runs lose zero completed pages.

## Project Layout

```text
halooglasi/
  __init__.py
  database.py      # SQLite WAL schema, upserts, price_history, stale queries, stats
  normalizer.py    # URL canonicalization, Serbian number/date/floor/area parsers
  scraper.py       # HTTP retry session, card parser, O(log P) sync, heartbeat verifier
tests/
  test_database.py
  test_normalizer.py
main.py            # Cross-platform CLI
requirements.txt
```

## Quickstart

```bash
pip install -r requirements.txt
```

### CLI Commands

```bash
# Full crawl (limit pages optionally for testing)
python main.py scrape --max-pages 5 --db rentals.db

# One-shot incremental sync + heartbeat verification of 20 stalest ads
python main.py sync --once --verify-batch 20 --db rentals.db

# Continuous sync loop (every 60s)
python main.py sync --interval 60 --verify-batch 20 --db rentals.db

# Verify oldest-checked active listings only
python main.py verify --batch 20 --db rentals.db

# Print summary statistics (counts, avg/median rent, EUR/m2, top municipalities)
python main.py stats --db rentals.db
```

## Running Tests

```bash
python -m unittest discover -s tests -v
```
