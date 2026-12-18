"""SQLite persistence layer with listing lifecycle and price history tracking."""

from __future__ import annotations

import sqlite3
import statistics
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

TRACKED_VERIFICATION_FIELDS = (
    "price_eur",
    "area_sqm",
    "municipality",
    "neighborhood",
    "street",
    "rooms",
    "floor",
    "total_floors",
    "heating_type",
    "furnishing",
    "advertiser_type",
)


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ISO-8601 seconds."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    """SQLite database manager for Halo Oglasi rental listings."""

    def __init__(self, db_path: str = "rentals.db") -> None:
        self.db_path = db_path
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS listings (
                    source_id TEXT PRIMARY KEY,
                    url TEXT NOT NULL UNIQUE,
                    title TEXT,
                    tier TEXT,
                    price_eur REAL,
                    area_sqm REAL,
                    price_per_sqm REAL,
                    city TEXT DEFAULT 'Beograd',
                    municipality TEXT,
                    neighborhood TEXT,
                    street TEXT,
                    rooms TEXT,
                    floor INTEGER,
                    total_floors INTEGER,
                    heating_type TEXT,
                    furnishing TEXT,
                    advertiser_type TEXT,
                    date_published TEXT,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    last_checked_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id TEXT NOT NULL,
                    price_eur REAL NOT NULL,
                    recorded_at TEXT NOT NULL,
                    FOREIGN KEY (source_id) REFERENCES listings(source_id)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_listings_active_checked ON listings(is_active, last_checked_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_listings_municipality ON listings(municipality)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_listings_price ON listings(price_eur)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_price_history_source ON price_history(source_id, recorded_at)"
            )

    def upsert_listings(self, listings: list[dict]) -> tuple[int, int]:
        """Insert new listings or update existing ones; returns (inserted, updated)."""
        if not listings:
            return 0, 0

        now = utc_now_iso()
        inserted = 0
        updated = 0

        with self._connect() as conn:
            for item in listings:
                source_id = item["source_id"]
                existing = conn.execute(
                    "SELECT price_eur FROM listings WHERE source_id = ?",
                    (source_id,),
                ).fetchone()

                seen_ts = item.get("scraped_at") or now
                params = {
                    "source_id": source_id,
                    "url": item["url"],
                    "title": item.get("title"),
                    "tier": item.get("tier"),
                    "price_eur": item.get("price_eur"),
                    "area_sqm": item.get("area_sqm"),
                    "price_per_sqm": item.get("price_per_sqm"),
                    "city": item.get("city") or "Beograd",
                    "municipality": item.get("municipality"),
                    "neighborhood": item.get("neighborhood"),
                    "street": item.get("street"),
                    "rooms": item.get("rooms"),
                    "floor": item.get("floor"),
                    "total_floors": item.get("total_floors"),
                    "heating_type": item.get("heating_type"),
                    "furnishing": item.get("furnishing"),
                    "advertiser_type": item.get("advertiser_type"),
                    "date_published": item.get("date_published"),
                    "first_seen_at": seen_ts,
                    "last_seen_at": seen_ts,
                    "last_checked_at": seen_ts,
                }

                conn.execute(
                    """
                    INSERT INTO listings (
                        source_id, url, title, tier, price_eur, area_sqm, price_per_sqm,
                        city, municipality, neighborhood, street, rooms, floor, total_floors,
                        heating_type, furnishing, advertiser_type, date_published,
                        is_active, first_seen_at, last_seen_at, last_checked_at
                    ) VALUES (
                        :source_id, :url, :title, :tier, :price_eur, :area_sqm, :price_per_sqm,
                        :city, :municipality, :neighborhood, :street, :rooms, :floor, :total_floors,
                        :heating_type, :furnishing, :advertiser_type, :date_published,
                        1, :first_seen_at, :last_seen_at, :last_checked_at
                    )
                    ON CONFLICT(source_id) DO UPDATE SET
                        url = excluded.url,
                        title = COALESCE(excluded.title, listings.title),
                        tier = COALESCE(excluded.tier, listings.tier),
                        price_eur = COALESCE(excluded.price_eur, listings.price_eur),
                        area_sqm = COALESCE(excluded.area_sqm, listings.area_sqm),
                        price_per_sqm = COALESCE(excluded.price_per_sqm, listings.price_per_sqm),
                        city = COALESCE(excluded.city, listings.city),
                        municipality = COALESCE(excluded.municipality, listings.municipality),
                        neighborhood = COALESCE(excluded.neighborhood, listings.neighborhood),
                        street = COALESCE(excluded.street, listings.street),
                        rooms = COALESCE(excluded.rooms, listings.rooms),
                        floor = COALESCE(excluded.floor, listings.floor),
                        total_floors = COALESCE(excluded.total_floors, listings.total_floors),
                        heating_type = COALESCE(excluded.heating_type, listings.heating_type),
                        furnishing = COALESCE(excluded.furnishing, listings.furnishing),
                        advertiser_type = COALESCE(excluded.advertiser_type, listings.advertiser_type),
                        date_published = COALESCE(excluded.date_published, listings.date_published),
                        is_active = 1,
                        last_seen_at = excluded.last_seen_at,
                        last_checked_at = excluded.last_checked_at
                    """,
                    params,
                )

                new_price = item.get("price_eur")
                if existing is None:
                    inserted += 1
                    if new_price is not None:
                        conn.execute(
                            "INSERT INTO price_history (source_id, price_eur, recorded_at) VALUES (?, ?, ?)",
                            (source_id, new_price, seen_ts),
                        )
                else:
                    updated += 1
                    old_price = existing["price_eur"]
                    if new_price is not None and old_price != new_price:
                        conn.execute(
                            "INSERT INTO price_history (source_id, price_eur, recorded_at) VALUES (?, ?, ?)",
                            (source_id, new_price, seen_ts),
                        )

        return inserted, updated

    def get_existing_ids(self) -> set[str]:
        """Return all known listing source_ids."""
        with self._connect() as conn:
            rows = conn.execute("SELECT source_id FROM listings").fetchall()
            return {row["source_id"] for row in rows}

    def get_stale_listings(self, limit: int = 20) -> list[dict]:
        """Return the oldest-checked active listings for heartbeat verification."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM listings
                WHERE is_active = 1
                ORDER BY last_checked_at ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def mark_inactive(self, source_id: str, checked_at: str | None = None) -> None:
        """Soft-delete a removed/expired listing by setting is_active = 0."""
        ts = checked_at or utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE listings
                SET is_active = 0, last_checked_at = ?
                WHERE source_id = ?
                """,
                (ts, source_id),
            )

    def update_verified_listing(
        self,
        source_id: str,
        updates: dict,
        checked_at: str | None = None,
    ) -> bool:
        """Update verified listing fields & price history; returns True if tracked data changed."""
        ts = checked_at or utc_now_iso()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM listings WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            if row is None:
                return False

            current = dict(row)
            merged = dict(current)
            changed = False

            for field in TRACKED_VERIFICATION_FIELDS:
                if field in updates and updates[field] is not None:
                    if updates[field] != current.get(field):
                        changed = True
                    merged[field] = updates[field]

            if "price_per_sqm" in updates and updates["price_per_sqm"] is not None:
                merged["price_per_sqm"] = updates["price_per_sqm"]

            price_changed = (
                updates.get("price_eur") is not None
                and updates.get("price_eur") != current.get("price_eur")
            )

            conn.execute(
                """
                UPDATE listings
                SET price_eur = :price_eur,
                    area_sqm = :area_sqm,
                    price_per_sqm = :price_per_sqm,
                    municipality = :municipality,
                    neighborhood = :neighborhood,
                    street = :street,
                    rooms = :rooms,
                    floor = :floor,
                    total_floors = :total_floors,
                    heating_type = :heating_type,
                    furnishing = :furnishing,
                    advertiser_type = :advertiser_type,
                    is_active = 1,
                    last_checked_at = :checked_at
                WHERE source_id = :source_id
                """,
                {
                    "price_eur": merged.get("price_eur"),
                    "area_sqm": merged.get("area_sqm"),
                    "price_per_sqm": merged.get("price_per_sqm"),
                    "municipality": merged.get("municipality"),
                    "neighborhood": merged.get("neighborhood"),
                    "street": merged.get("street"),
                    "rooms": merged.get("rooms"),
                    "floor": merged.get("floor"),
                    "total_floors": merged.get("total_floors"),
                    "heating_type": merged.get("heating_type"),
                    "furnishing": merged.get("furnishing"),
                    "advertiser_type": merged.get("advertiser_type"),
                    "checked_at": ts,
                    "source_id": source_id,
                },
            )

            if price_changed:
                conn.execute(
                    "INSERT INTO price_history (source_id, price_eur, recorded_at) VALUES (?, ?, ?)",
                    (source_id, merged["price_eur"], ts),
                )

            return changed

    def get_stats(self) -> dict:
        """Return summary statistics for the local rental database."""
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
            active = conn.execute("SELECT COUNT(*) FROM listings WHERE is_active = 1").fetchone()[0]
            inactive = total - active
            price_history_count = conn.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]

            tier_rows = conn.execute(
                """
                SELECT COALESCE(tier, 'Unknown') AS tier, COUNT(*) AS cnt
                FROM listings
                WHERE is_active = 1
                GROUP BY tier
                ORDER BY cnt DESC
                """
            ).fetchall()
            tiers = {row["tier"]: row["cnt"] for row in tier_rows}

            prices = [
                row[0]
                for row in conn.execute(
                    "SELECT price_eur FROM listings WHERE is_active = 1 AND price_eur IS NOT NULL"
                ).fetchall()
            ]
            ppsqm = [
                row[0]
                for row in conn.execute(
                    "SELECT price_per_sqm FROM listings WHERE is_active = 1 AND price_per_sqm IS NOT NULL"
                ).fetchall()
            ]

            muni_rows = conn.execute(
                """
                SELECT
                    COALESCE(municipality, 'Unknown') AS municipality,
                    COUNT(*) AS count,
                    ROUND(AVG(price_eur), 2) AS avg_price,
                    ROUND(AVG(price_per_sqm), 2) AS avg_ppsqm
                FROM listings
                WHERE is_active = 1
                GROUP BY municipality
                ORDER BY count DESC
                LIMIT 8
                """
            ).fetchall()

            return {
                "total_listings": total,
                "active_listings": active,
                "inactive_listings": inactive,
                "price_history_entries": price_history_count,
                "tiers": tiers,
                "avg_price_eur": round(statistics.mean(prices), 2) if prices else None,
                "median_price_eur": round(statistics.median(prices), 2) if prices else None,
                "avg_price_per_sqm": round(statistics.mean(ppsqm), 2) if ppsqm else None,
                "median_price_per_sqm": round(statistics.median(ppsqm), 2) if ppsqm else None,
                "top_municipalities": [dict(r) for r in muni_rows],
            }
