"""CLI entry point for the Halo Oglasi Belgrade rental scraper and freshness tracker."""

from __future__ import annotations

import argparse
import logging
import sys
import time

from halooglasi.database import Database
from halooglasi.scraper import HaloOglasiScraper


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Halo Oglasi Belgrade apartment rental scraper and freshness tracker."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # scrape
    scrape_p = subparsers.add_parser("scrape", help="Run a full paginated crawl from page 1.")
    scrape_p.add_argument("--max-pages", type=int, default=None, help="Maximum pages to scrape.")
    scrape_p.add_argument("--db", default="rentals.db", help="Path to SQLite database.")
    scrape_p.add_argument("--delay-min", type=float, default=0.8, help="Min delay between pages (s).")
    scrape_p.add_argument("--delay-max", type=float, default=1.6, help="Max delay between pages (s).")

    # sync
    sync_p = subparsers.add_parser(
        "sync",
        help="Run O(log P) tier-boundary incremental sync + heartbeat freshness check.",
    )
    sync_p.add_argument("--once", action="store_true", help="Run a single sync cycle and exit.")
    sync_p.add_argument("--interval", type=int, default=60, help="Seconds between continuous sync cycles.")
    sync_p.add_argument("--verify-batch", type=int, default=20, help="Stale listings to verify per cycle.")
    sync_p.add_argument("--db", default="rentals.db", help="Path to SQLite database.")
    sync_p.add_argument("--delay-min", type=float, default=0.8, help="Min delay between requests (s).")
    sync_p.add_argument("--delay-max", type=float, default=1.6, help="Max delay between requests (s).")

    # verify
    verify_p = subparsers.add_parser("verify", help="Verify oldest-checked active listings.")
    verify_p.add_argument("--batch", type=int, default=20, help="Number of stale listings to verify.")
    verify_p.add_argument("--db", default="rentals.db", help="Path to SQLite database.")
    verify_p.add_argument("--delay-min", type=float, default=0.8, help="Min delay between requests (s).")
    verify_p.add_argument("--delay-max", type=float, default=1.6, help="Max delay between requests (s).")

    # stats
    stats_p = subparsers.add_parser("stats", help="Print summary statistics from the database.")
    stats_p.add_argument("--db", default="rentals.db", help="Path to SQLite database.")

    return parser


def print_stats(db: Database) -> None:
    stats = db.get_stats()
    print("\n=== Halo Oglasi Belgrade Rentals — Database Summary ===")
    print(f"Total listings:        {stats['total_listings']}")
    print(f"  Active:              {stats['active_listings']}")
    print(f"  Inactive:            {stats['inactive_listings']}")
    print(f"Price history entries: {stats['price_history_entries']}")
    if stats["tiers"]:
        tier_str = ", ".join(f"{k}: {v}" for k, v in stats["tiers"].items())
        print(f"Active by tier:        {tier_str}")
    if stats["avg_price_eur"] is not None:
        print(
            f"Monthly rent (EUR):    avg {stats['avg_price_eur']:.2f} | "
            f"median {stats['median_price_eur']:.2f}"
        )
    if stats["avg_price_per_sqm"] is not None:
        print(
            f"Price per sqm (EUR):   avg {stats['avg_price_per_sqm']:.2f} | "
            f"median {stats['median_price_per_sqm']:.2f}"
        )
    if stats["top_municipalities"]:
        print("\nTop municipalities (active):")
        for row in stats["top_municipalities"]:
            avg_p = f"{row['avg_price']:.0f} EUR" if row["avg_price"] is not None else "n/a"
            avg_m2 = f"{row['avg_ppsqm']:.2f} EUR/m2" if row["avg_ppsqm"] is not None else "n/a"
            print(f"  - {row['municipality']}: {row['count']} listings | avg {avg_p} | {avg_m2}")
    print()


def main() -> int:
    configure_logging()
    logger = logging.getLogger("main")
    args = build_parser().parse_args()
    db = Database(args.db)

    if args.command == "stats":
        print_stats(db)
        return 0

    scraper = HaloOglasiScraper(delay_min=args.delay_min, delay_max=args.delay_max)

    try:
        if args.command == "scrape":
            summary = scraper.scrape_full(db=db, max_pages=args.max_pages)
            logger.info("Full scrape finished: %s", summary)
        elif args.command == "verify":
            summary = scraper.run_heartbeat(db=db, batch_size=args.batch)
            logger.info("Verification finished: %s", summary)
        elif args.command == "sync":
            while True:
                sync_summary = scraper.sync_incremental(db=db)
                logger.info("Incremental sync finished: %s", sync_summary)
                if args.verify_batch > 0:
                    hb_summary = scraper.run_heartbeat(db=db, batch_size=args.verify_batch)
                    logger.info("Heartbeat finished: %s", hb_summary)
                if args.once:
                    break
                logger.info("Sleeping %ds before next sync cycle...", args.interval)
                time.sleep(args.interval)
    except KeyboardInterrupt:
        logger.info("Interrupted by user (Ctrl+C). All completed transactions are safely committed.")
        return 130

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
