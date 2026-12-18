"""Pure parsing and normalization utilities for Halo Oglasi listings."""

from __future__ import annotations

import re
from datetime import datetime

BASE_URL = "https://www.halooglasi.com"

_ROMAN_VALUES = {
    "I": 1,
    "V": 5,
    "X": 10,
    "L": 50,
}
_ROMAN_RE = re.compile(r"^[IVXL]+$")
_THOUSANDS_DOT_RE = re.compile(r"^\d{1,3}(?:\.\d{3})+$")
_SERBIAN_DATE_RE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})\.?")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def canonicalize_url(raw_href: str | None) -> str:
    """Resolve relative Halo Oglasi links and strip query/fragment parameters."""
    if not raw_href:
        return ""
    href = raw_href.strip()
    if href.startswith("/"):
        href = f"{BASE_URL}{href}"
    elif not href.startswith("http"):
        href = f"{BASE_URL}/{href.lstrip('/')}"
    return href.split("?", 1)[0].split("#", 1)[0]


def _parse_serbian_number(raw_value: object) -> float | None:
    """Parse Serbian-formatted numbers ('.' thousands, ',' decimal) into a float."""
    if raw_value is None:
        return None
    if isinstance(raw_value, bool):
        return None
    if isinstance(raw_value, (int, float)):
        val = float(raw_value)
        return val if val > 0 else None

    text = str(raw_value).strip()
    if not text:
        return None

    cleaned = re.sub(r"[^\d.,]", "", text)
    if not cleaned:
        return None

    if "." in cleaned and "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "." in cleaned and _THOUSANDS_DOT_RE.match(cleaned):
        cleaned = cleaned.replace(".", "")
    else:
        cleaned = cleaned.replace(",", ".")

    match = re.search(r"\d+(?:\.\d+)?", cleaned)
    if not match:
        return None
    try:
        val = float(match.group(0))
        return val if val > 0 else None
    except ValueError:
        return None


def normalize_price(price_str: object) -> float | None:
    """Parse listing price in EUR; returns None for missing or 'Na upit'."""
    if price_str is None:
        return None
    if isinstance(price_str, str) and "upit" in price_str.lower():
        return None
    return _parse_serbian_number(price_str)


def normalize_area(area_str: object) -> float | None:
    """Parse apartment area in m2, stripping 'm2'/'m²' before digit extraction."""
    if area_str is None:
        return None
    if isinstance(area_str, (int, float)) and not isinstance(area_str, bool):
        val = float(area_str)
        return val if val > 0 else None

    stripped = re.sub(r"m\s*[2²]", "", str(area_str), flags=re.IGNORECASE)
    return _parse_serbian_number(stripped)


def roman_to_int(token: str | None) -> int | None:
    """Convert a Roman numeral string (e.g. 'VIII', 'IV') to an integer."""
    if not token:
        return None
    upper = token.strip().upper()
    if not _ROMAN_RE.match(upper):
        return None

    total = 0
    prev = 0
    for ch in reversed(upper):
        val = _ROMAN_VALUES[ch]
        if val < prev:
            total -= val
        else:
            total += val
        prev = val
    return total if 1 <= total <= 100 else None


def _parse_single_floor(token: str | None) -> int | None:
    """Parse a single floor token (Roman, Arabic, PR, VPR, SU, PSUT)."""
    if token is None:
        return None
    s = str(token).strip()
    if not s:
        return None

    lower = s.lower()
    if any(k in lower for k in ("suteren", "psut", "sut", "su")):
        return -1
    if any(k in lower for k in ("prizemlje", "vpr", "vp", "pr")):
        return 0
    if "potkrovlje" in lower or lower == "pk":
        return None

    if re.fullmatch(r"-?\d+", s):
        return int(s)

    roman = roman_to_int(s)
    if roman is not None:
        return roman

    return None


def _parse_total_floors(token: str | None) -> int | None:
    """Parse the total building floor count from a floor denominator token."""
    if token is None:
        return None
    s = str(token).strip()
    if not s:
        return None

    match = re.search(r"\d+", s)
    if match:
        return int(match.group(0))

    return roman_to_int(s)


def parse_floor_info(floor_str: object) -> tuple[int | None, int | None]:
    """Parse Halo Oglasi 'Spratnost' (e.g. 'VIII/9', 'PR/5', 'VI') into (floor, total)."""
    if floor_str is None:
        return None, None
    s = str(floor_str).strip()
    if not s:
        return None, None

    if "/" in s:
        floor_part, total_part = s.split("/", 1)
        return _parse_single_floor(floor_part), _parse_total_floors(total_part)

    return _parse_single_floor(s), None


def parse_floor_pair(sprat_val: object, sprat_od_val: object) -> tuple[int | None, int | None]:
    """Parse separate floor and total-floors values from detail-page JSON."""
    floor = _parse_single_floor(None if sprat_val is None else str(sprat_val))
    total = _parse_total_floors(None if sprat_od_val is None else str(sprat_od_val))
    return floor, total


def normalize_rooms(rooms_str: object) -> str | None:
    """Normalize room count labels such as '2.0', '2.5', or '5+'."""
    if rooms_str is None:
        return None
    cleaned = str(rooms_str).strip()
    return cleaned or None


def normalize_date(date_str: object) -> str | None:
    """Convert Serbian date ('18.12.2026.') or ISO date to 'YYYY-MM-DD'."""
    if not date_str:
        return None
    s = str(date_str).strip()
    if _ISO_DATE_RE.match(s):
        return s

    match = _SERBIAN_DATE_RE.search(s)
    if not match:
        return None

    day, month, year = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    try:
        return datetime(year, month, day).strftime("%Y-%m-%d")
    except ValueError:
        return None


def normalize_advertiser(adv_str: object) -> str | None:
    """Normalize advertiser label to 'Vlasnik' or 'Agencija'."""
    if not adv_str:
        return None
    lower = str(adv_str).strip().lower()
    if not lower:
        return None
    if "vlasnik" in lower or "investitor" in lower:
        return "Vlasnik"
    if "agenc" in lower:
        return "Agencija"
    return None


def normalize_heating(heating_str: object) -> str | None:
    """Normalize Serbian heating type labels."""
    if not heating_str:
        return None
    raw = str(heating_str).strip()
    if not raw:
        return None
    lower = raw.lower()
    if "centralno" in lower or lower == "cg":
        return "CG"
    if "etazno" in lower or "etažno" in lower or lower == "eg":
        return "EG"
    if "termoakumulaciona" in lower or lower == "ta":
        return "TA"
    if "gas" in lower:
        return "Gas"
    if "norveski" in lower or "norveški" in lower:
        return "Norveški radijatori"
    if "klima" in lower:
        return "Klima"
    return raw


def normalize_furnishing(furn_str: object) -> str | None:
    """Normalize furnishing state to 'Namešten', 'Polunamešten', or 'Prazan'."""
    if not furn_str:
        return None
    lower = str(furn_str).strip().lower()
    if not lower:
        return None
    if "polunamešten" in lower or "polunamesten" in lower:
        return "Polunamešten"
    if "namešten" in lower or "namesten" in lower or "opremljen" in lower:
        return "Namešten"
    if "prazan" in lower or "nenamesten" in lower or "nenamešten" in lower:
        return "Prazan"
    return None


def calculate_price_per_sqm(price_eur: float | None, area_sqm: float | None) -> float | None:
    """Calculate rounded EUR/m2 when both price and area are positive."""
    if price_eur and area_sqm and price_eur > 0 and area_sqm > 0:
        return round(price_eur / area_sqm, 2)
    return None
