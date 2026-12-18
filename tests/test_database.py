import os
import sqlite3
import tempfile
import unittest
from contextlib import closing

from halooglasi.database import Database


def _sample_listing(
    source_id: str = "1001",
    price_eur: float = 800.0,
    area_sqm: float = 50.0,
    scraped_at: str = "2026-12-18T10:00:00Z",
) -> dict:
    return {
        "source_id": source_id,
        "url": f"https://www.halooglasi.com/nekretnine/izdavanje-stanova/test/{source_id}",
        "title": "Test Apartment",
        "tier": "Premium",
        "price_eur": price_eur,
        "area_sqm": area_sqm,
        "price_per_sqm": round(price_eur / area_sqm, 2),
        "city": "Beograd",
        "municipality": "Opština Vračar",
        "neighborhood": "Čubura",
        "street": "Makenzijeva",
        "rooms": "2.0",
        "floor": 3,
        "total_floors": 5,
        "heating_type": None,
        "furnishing": None,
        "advertiser_type": "Vlasnik",
        "date_published": "2026-12-18",
        "scraped_at": scraped_at,
    }


class TestDatabase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test.db")
        self.db = Database(self.db_path)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_upsert_and_price_history(self) -> None:
        ins, upd = self.db.upsert_listings([_sample_listing(price_eur=800.0, scraped_at="2026-12-18T10:00:00Z")])
        self.assertEqual((ins, upd), (1, 0))

        # Re-upsert same price: preserve first_seen_at, do not duplicate price_history
        ins, upd = self.db.upsert_listings([_sample_listing(price_eur=800.0, scraped_at="2026-12-18T11:00:00Z")])
        self.assertEqual((ins, upd), (0, 1))

        with closing(sqlite3.connect(self.db_path)) as conn:
            row = conn.execute(
                "SELECT first_seen_at, last_seen_at FROM listings WHERE source_id = '1001'"
            ).fetchone()
            self.assertEqual(row, ("2026-12-18T10:00:00Z", "2026-12-18T11:00:00Z"))
            hist_cnt = conn.execute("SELECT COUNT(*) FROM price_history WHERE source_id = '1001'").fetchone()[0]
            self.assertEqual(hist_cnt, 1)

        # Upsert with changed price: appends a second price_history row
        self.db.upsert_listings([_sample_listing(price_eur=750.0, scraped_at="2026-12-18T12:00:00Z")])
        with closing(sqlite3.connect(self.db_path)) as conn:
            hist_prices = [
                r[0]
                for r in conn.execute(
                    "SELECT price_eur FROM price_history WHERE source_id = '1001' ORDER BY id ASC"
                ).fetchall()
            ]
            self.assertEqual(hist_prices, [800.0, 750.0])

    def test_stale_ordering_and_soft_delete(self) -> None:
        self.db.upsert_listings(
            [
                _sample_listing(source_id="old", scraped_at="2026-12-18T08:00:00Z"),
                _sample_listing(source_id="new", scraped_at="2026-12-18T12:00:00Z"),
            ]
        )
        stale = self.db.get_stale_listings(limit=2)
        self.assertEqual([item["source_id"] for item in stale], ["old", "new"])

        self.db.mark_inactive("old", checked_at="2026-12-18T13:00:00Z")
        stale_after = self.db.get_stale_listings(limit=5)
        self.assertEqual([item["source_id"] for item in stale_after], ["new"])

    def test_update_verified_listing_enriches_and_tracks_price(self) -> None:
        self.db.upsert_listings([_sample_listing(source_id="2002", price_eur=900.0)])

        changed = self.db.update_verified_listing(
            "2002",
            {
                "price_eur": 850.0,
                "price_per_sqm": 17.0,
                "heating_type": "CG",
                "furnishing": "Namešten",
            },
            checked_at="2026-12-18T14:00:00Z",
        )
        self.assertTrue(changed)

        stats = self.db.get_stats()
        self.assertEqual(stats["active_listings"], 1)
        self.assertEqual(stats["price_history_entries"], 2)


if __name__ == "__main__":
    unittest.main()
