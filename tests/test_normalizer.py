import unittest

from halooglasi.normalizer import (
    calculate_price_per_sqm,
    canonicalize_url,
    normalize_advertiser,
    normalize_area,
    normalize_date,
    normalize_price,
    parse_floor_info,
    parse_floor_pair,
    roman_to_int,
)


class TestNormalizer(unittest.TestCase):
    def test_normalize_area(self) -> None:
        self.assertEqual(normalize_area("30\xa0m2"), 30.0)
        self.assertEqual(normalize_area("110 m2"), 110.0)
        self.assertEqual(normalize_area("53,5 m²"), 53.5)
        self.assertEqual(normalize_area("45.5m2"), 45.5)
        self.assertIsNone(normalize_area(""))
        self.assertIsNone(normalize_area(None))

    def test_normalize_price(self) -> None:
        self.assertEqual(normalize_price("1.200\xa0€"), 1200.0)
        self.assertEqual(normalize_price("450 €"), 450.0)
        self.assertEqual(normalize_price("1.250,50 €"), 1250.5)
        self.assertEqual(normalize_price(1200.0), 1200.0)
        self.assertIsNone(normalize_price("Na upit"))
        self.assertIsNone(normalize_price(""))

    def test_roman_to_int(self) -> None:
        self.assertEqual(roman_to_int("I"), 1)
        self.assertEqual(roman_to_int("IV"), 4)
        self.assertEqual(roman_to_int("VIII"), 8)
        self.assertEqual(roman_to_int("XII"), 12)
        self.assertIsNone(roman_to_int("PR"))

    def test_parse_floor_info(self) -> None:
        self.assertEqual(parse_floor_info("VIII/9"), (8, 9))
        self.assertEqual(parse_floor_info("IV/7"), (4, 7))
        self.assertEqual(parse_floor_info("VI"), (6, None))
        self.assertEqual(parse_floor_info("PR/5"), (0, 5))
        self.assertEqual(parse_floor_info("VPR/4"), (0, 4))
        self.assertEqual(parse_floor_info("SU/3"), (-1, 3))
        self.assertEqual(parse_floor_info("PSUT/5"), (-1, 5))
        self.assertEqual(parse_floor_info("3/6"), (3, 6))
        self.assertEqual(parse_floor_info(""), (None, None))

    def test_parse_floor_pair(self) -> None:
        self.assertEqual(parse_floor_pair("8", "9"), (8, 9))
        self.assertEqual(parse_floor_pair("PR", "5"), (0, 5))
        self.assertEqual(parse_floor_pair("SU", None), (-1, None))

    def test_normalize_date(self) -> None:
        self.assertEqual(normalize_date("18.12.2026."), "2026-12-18")
        self.assertEqual(normalize_date("2026-12-18"), "2026-12-18")
        self.assertIsNone(normalize_date("invalid"))

    def test_canonicalize_url(self) -> None:
        self.assertEqual(
            canonicalize_url("/nekretnine/izdavanje-stanova/stan/5425646782526?kid=4"),
            "https://www.halooglasi.com/nekretnine/izdavanje-stanova/stan/5425646782526",
        )
        self.assertEqual(
            canonicalize_url("https://www.halooglasi.com/nekretnine/a/123#section"),
            "https://www.halooglasi.com/nekretnine/a/123",
        )

    def test_advertiser_and_price_per_sqm(self) -> None:
        self.assertEqual(normalize_advertiser("Vlasnik"), "Vlasnik")
        self.assertEqual(normalize_advertiser("Agencija"), "Agencija")
        self.assertIsNone(normalize_advertiser(""))
        self.assertEqual(calculate_price_per_sqm(1200.0, 50.0), 24.0)
        self.assertIsNone(calculate_price_per_sqm(1200.0, None))


if __name__ == "__main__":
    unittest.main()
