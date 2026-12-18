"""Halo Oglasi scraper, O(log P) tier-boundary syncer, and freshness verifier."""

from __future__ import annotations

import json
import logging
import random
import re
import time
from typing import Iterable

import requests
from bs4 import BeautifulSoup, Tag

from halooglasi.database import Database, utc_now_iso
from halooglasi.normalizer import (
    calculate_price_per_sqm,
    canonicalize_url,
    normalize_advertiser,
    normalize_area,
    normalize_date,
    normalize_furnishing,
    normalize_heating,
    normalize_price,
    normalize_rooms,
    parse_floor_info,
    parse_floor_pair,
)

logger = logging.getLogger(__name__)

SEARCH_URL = "https://www.halooglasi.com/nekretnine/izdavanje-stanova/beograd"
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "sr-RS,sr;q=0.9,en-US;q=0.8,en;q=0.7",
}

_CLASSIFIED_RE = re.compile(
    r"QuidditaEnvironment\.CurrentClassified\s*=\s*(\{.*?\});",
    re.DOTALL,
)
_ACTIVE_RE = re.compile(
    r"QuidditaEnvironment\.IsCurrentAdActive\s*=\s*(true|false)",
)
_TRAILING_ID_RE = re.compile(r"/(\d+)(?:$|\?)")


def _extract_tier(classes: Iterable[str]) -> str:
    lowered = {c.lower() for c in classes}
    if "premium" in lowered:
        return "Premium"
    if "top" in lowered:
        return "Top"
    return "Standard"


def _clean_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


class HaloOglasiScraper:
    """HTTP scraper and freshness verifier for Halo Oglasi Belgrade rentals."""

    def __init__(
        self,
        timeout: int = 15,
        delay_min: float = 0.8,
        delay_max: float = 1.6,
        probe_delay_min: float = 0.3,
        probe_delay_max: float = 0.6,
        max_retries: int = 3,
    ) -> None:
        self.timeout = timeout
        self.delay_min = delay_min
        self.delay_max = delay_max
        self.probe_delay_min = probe_delay_min
        self.probe_delay_max = probe_delay_max
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)

    def _sleep(self, low: float, high: float) -> None:
        if high > 0:
            time.sleep(random.uniform(low, max(low, high)))

    def _get(self, url: str) -> requests.Response:
        """Execute GET with exponential backoff on transient failures, 429, or 5xx."""
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(url, timeout=self.timeout)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    backoff = 2 ** (attempt - 1) + random.uniform(0.1, 0.5)
                    logger.warning(
                        "HTTP %s for %s (attempt %d/%d); retrying in %.1fs",
                        resp.status_code,
                        url,
                        attempt,
                        self.max_retries,
                        backoff,
                    )
                    time.sleep(backoff)
                    continue
                return resp
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    backoff = 2 ** (attempt - 1) + random.uniform(0.1, 0.5)
                    logger.warning(
                        "Request error for %s (%s, attempt %d/%d); retrying in %.1fs",
                        url,
                        exc,
                        attempt,
                        self.max_retries,
                        backoff,
                    )
                    time.sleep(backoff)
        raise RuntimeError(f"Failed GET {url} after {self.max_retries} attempts: {last_exc}")

    def parse_listing_card(self, ad_el: Tag) -> dict | None:
        """Parse a single '.product-item' listing card from a search results page."""
        classes = ad_el.get("class") or []
        if any("banner" in c.lower() for c in classes):
            return None

        title_el = ad_el.select_one(".product-title a")
        if not title_el:
            return None

        canonical_url = canonicalize_url(title_el.get("href"))
        if not canonical_url:
            return None

        source_id = _clean_text(ad_el.get("data-id"))
        if not source_id:
            match = _TRAILING_ID_RE.search(canonical_url)
            if not match:
                return None
            source_id = match.group(1)

        price_el = ad_el.select_one(".central-feature span")
        price_eur = normalize_price(price_el.text if price_el else None)

        loc_items = [_clean_text(li.text) for li in ad_el.select(".subtitle-places li")]
        city = loc_items[0] if len(loc_items) > 0 and loc_items[0] else "Beograd"
        municipality = loc_items[1] if len(loc_items) > 1 else None
        neighborhood = loc_items[2] if len(loc_items) > 2 else None
        street = loc_items[3] if len(loc_items) > 3 else None

        area_sqm: float | None = None
        rooms: str | None = None
        floor: int | None = None
        total_floors: int | None = None

        for li in ad_el.select(".product-features li"):
            val_wrapper = li.select_one(".value-wrapper")
            if not val_wrapper:
                continue
            legend_el = val_wrapper.select_one(".legend")
            if not legend_el:
                continue
            legend = legend_el.text.strip()
            raw_val = val_wrapper.text.replace(legend, "", 1).strip()

            if "Kvadratura" in legend:
                area_sqm = normalize_area(raw_val)
            elif "Broj soba" in legend:
                rooms = normalize_rooms(raw_val)
            elif "Spratnost" in legend:
                floor, total_floors = parse_floor_info(raw_val)

        adv_el = ad_el.select_one(".basic-info")
        advertiser_type = normalize_advertiser(adv_el.text if adv_el else None)

        pub_el = ad_el.select_one(".publish-date")
        date_published = normalize_date(pub_el.text if pub_el else None)

        return {
            "source_id": source_id,
            "url": canonical_url,
            "title": _clean_text(title_el.text),
            "tier": _extract_tier(classes),
            "price_eur": price_eur,
            "area_sqm": area_sqm,
            "price_per_sqm": calculate_price_per_sqm(price_eur, area_sqm),
            "city": city,
            "municipality": municipality,
            "neighborhood": neighborhood,
            "street": street,
            "rooms": rooms,
            "floor": floor,
            "total_floors": total_floors,
            "heating_type": None,
            "furnishing": None,
            "advertiser_type": advertiser_type,
            "date_published": date_published,
            "scraped_at": utc_now_iso(),
        }

    def fetch_page(self, page_num: int) -> tuple[list[dict], set[str]]:
        """Fetch and parse one search results page; returns (listings, tiers_present)."""
        url = f"{SEARCH_URL}?page={page_num}"
        resp = self._get(url)
        if resp.status_code != 200:
            logger.warning("Page %d returned HTTP %s", page_num, resp.status_code)
            return [], set()

        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.select(".product-item")
        listings: list[dict] = []
        tiers: set[str] = set()

        for card in cards:
            parsed = self.parse_listing_card(card)
            if parsed is not None:
                listings.append(parsed)
                tiers.add(parsed["tier"])

        return listings, tiers

    def scrape_full(self, db: Database, max_pages: int | None = None) -> dict:
        """Scrape listing pages sequentially starting from page 1 and upsert per page."""
        page = 1
        pages_scraped = 0
        listings_seen = 0
        total_inserted = 0
        total_updated = 0

        while True:
            if max_pages is not None and page > max_pages:
                logger.info("Reached max_pages=%d; stopping full scrape.", max_pages)
                break

            logger.info("Scraping page %d...", page)
            page_listings, _ = self.fetch_page(page)
            if not page_listings:
                logger.info("No listings on page %d; end of results.", page)
                break

            inserted, updated = db.upsert_listings(page_listings)
            pages_scraped += 1
            listings_seen += len(page_listings)
            total_inserted += inserted
            total_updated += updated
            logger.info(
                "Page %d saved: %d parsed (%d inserted, %d updated).",
                page,
                len(page_listings),
                inserted,
                updated,
            )

            page += 1
            if max_pages is None or page <= max_pages:
                self._sleep(self.delay_min, self.delay_max)

        return {
            "pages_scraped": pages_scraped,
            "listings_seen": listings_seen,
            "inserted": total_inserted,
            "updated": total_updated,
        }

    def find_tier_boundaries(
        self,
        max_upper_bound: int = 2048,
        page_cache: dict[int, tuple[list[dict], set[str]]] | None = None,
    ) -> tuple[int, int, int]:
        """Locate (top_start, std_start, upper_bound) in O(log P) page fetches."""
        cache = page_cache if page_cache is not None else {}

        def get_tiers(p: int) -> set[str]:
            if p not in cache:
                cache[p] = self.fetch_page(p)
                self._sleep(self.probe_delay_min, self.probe_delay_max)
            return cache[p][1]

        upper_bound = 32
        while upper_bound < max_upper_bound:
            tiers = get_tiers(upper_bound)
            if not tiers or "Standard" in tiers:
                break
            upper_bound *= 2
        upper_bound = min(upper_bound, max_upper_bound)

        def binary_search_first(low: int, high: int, target_tiers: set[str]) -> int:
            ans = high
            while low <= high:
                mid = (low + high) // 2
                tiers = get_tiers(mid)
                if not tiers:
                    high = mid - 1
                    continue
                if tiers & target_tiers:
                    ans = mid
                    high = mid - 1
                else:
                    low = mid + 1
            return ans

        top_start = binary_search_first(1, upper_bound, {"Top", "Standard"})
        std_start = binary_search_first(top_start, upper_bound, {"Standard"})
        return top_start, std_start, upper_bound

    def sync_incremental(self, db: Database, consecutive_seen_limit: int = 3) -> dict:
        """Sync newly published listings across Premium, Top, and Standard tiers."""
        existing_ids = db.get_existing_ids()
        page_cache: dict[int, tuple[list[dict], set[str]]] = {}
        top_start, std_start, upper_bound = self.find_tier_boundaries(page_cache=page_cache)
        logger.info(
            "Tier boundaries detected: Premium (1-%d), Top (%d-%d), Standard (%d+)",
            max(1, top_start - 1),
            top_start,
            max(top_start, std_start - 1),
            std_start,
        )

        visited_pages: set[int] = set()
        total_inserted = 0
        total_updated = 0
        pages_scanned = 0

        phases = [
            ("Premium", 1, top_start),
            ("Top", top_start, std_start),
            ("Standard", std_start, None),
        ]

        for tier_name, start_page, end_page in phases:
            page = start_page
            consecutive_seen = 0
            while end_page is None or page <= end_page:
                if page in page_cache:
                    page_listings, _ = page_cache[page]
                else:
                    page_listings, _ = self.fetch_page(page)
                    page_cache[page] = (page_listings, {item["tier"] for item in page_listings})
                    self._sleep(self.delay_min, self.delay_max)

                if not page_listings:
                    break

                if page not in visited_pages:
                    visited_pages.add(page)
                    pages_scanned += 1

                tier_items = [item for item in page_listings if item["tier"] == tier_name]
                new_items = [item for item in page_listings if item["source_id"] not in existing_ids]
                new_ids = {item["source_id"] for item in new_items}

                if new_items:
                    ins, upd = db.upsert_listings(new_items)
                    total_inserted += ins
                    total_updated += upd
                    existing_ids.update(new_ids)

                caught_up = False
                for item in tier_items:
                    if item["source_id"] not in new_ids:
                        consecutive_seen += 1
                        if consecutive_seen >= consecutive_seen_limit:
                            caught_up = True
                            break
                    else:
                        consecutive_seen = 0

                if caught_up:
                    logger.info(
                        "[%s] Caught up with known listings at page %d.",
                        tier_name,
                        page,
                    )
                    break

                if end_page is not None and page >= end_page:
                    break
                page += 1

        return {
            "new_listings": total_inserted,
            "updated_listings": total_updated,
            "pages_scanned": pages_scanned,
            "boundaries": {
                "top_start": top_start,
                "std_start": std_start,
                "upper_bound": upper_bound,
            },
        }

    def verify_listing(self, listing: dict) -> tuple[str, dict]:
        """Verify an existing listing's detail page; returns ('active'|'inactive'|'error', updates)."""
        url = listing["url"]
        try:
            resp = self._get(url)
        except RuntimeError as exc:
            logger.warning("Verification request failed for %s: %s", url, exc)
            return "error", {}

        if resp.status_code == 404 or "/404" in resp.url:
            return "inactive", {}

        if resp.status_code != 200:
            logger.warning("Skipping %s (HTTP %s)", url, resp.status_code)
            return "error", {}

        html = resp.text
        lowered = html.lower()
        classified_match = _CLASSIFIED_RE.search(html)
        if not classified_match:
            if "više nije u ponudi" in lowered or "vise nije u ponudi" in lowered:
                return "inactive", {}
            logger.warning("Missing QuidditaEnvironment.CurrentClassified on %s", url)
            return "error", {}

        try:
            data = json.loads(classified_match.group(1))
        except json.JSONDecodeError as exc:
            logger.warning("Invalid CurrentClassified JSON on %s: %s", url, exc)
            return "error", {}

        active_match = _ACTIVE_RE.search(html)
        is_active_flag = (active_match.group(1) == "true") if active_match else True
        state_id = data.get("StateId")
        if state_id not in (101, 106) or not is_active_flag:
            return "inactive", {}

        of = data.get("OtherFields") or {}
        price_eur = normalize_price(of.get("cena_d"))
        area_sqm = normalize_area(of.get("kvadratura_d"))
        floor, total_floors = parse_floor_pair(of.get("sprat_s"), of.get("sprat_od_s"))

        updates = {
            "price_eur": price_eur,
            "area_sqm": area_sqm,
            "price_per_sqm": calculate_price_per_sqm(price_eur, area_sqm),
            "municipality": _clean_text(of.get("lokacija_s")),
            "neighborhood": _clean_text(of.get("mikrolokacija_s")),
            "street": _clean_text(of.get("ulica_t")),
            "rooms": normalize_rooms(of.get("broj_soba_s")),
            "floor": floor,
            "total_floors": total_floors,
            "heating_type": normalize_heating(of.get("grejanje_s")),
            "furnishing": normalize_furnishing(of.get("namestenost_s")),
            "advertiser_type": normalize_advertiser(of.get("oglasivac_nekretnine_s")),
        }
        return "active", updates

    def run_heartbeat(self, db: Database, batch_size: int = 20) -> dict:
        """Verify the stalest active listings against Halo Oglasi detail pages."""
        stale = db.get_stale_listings(limit=batch_size)
        summary = {
            "checked": 0,
            "updated": 0,
            "unchanged": 0,
            "deactivated": 0,
            "errors": 0,
        }

        for idx, listing in enumerate(stale, start=1):
            source_id = listing["source_id"]
            logger.info("[%d/%d] Verifying %s...", idx, len(stale), listing["url"])
            status, updates = self.verify_listing(listing)
            summary["checked"] += 1
            now = utc_now_iso()

            if status == "inactive":
                db.mark_inactive(source_id, checked_at=now)
                summary["deactivated"] += 1
                logger.info("  -> Marked inactive: %s", source_id)
            elif status == "active":
                changed = db.update_verified_listing(source_id, updates, checked_at=now)
                if changed:
                    summary["updated"] += 1
                    logger.info("  -> Updated/enriched listing: %s", source_id)
                else:
                    summary["unchanged"] += 1
            else:
                summary["errors"] += 1

            if idx < len(stale):
                self._sleep(self.delay_min, self.delay_max)

        return summary
