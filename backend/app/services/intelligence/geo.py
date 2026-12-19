"""Where a country / city is: GeoNames lookup built by scripts/build_geo_places.py. No guessing:
a place that is not in the table is reported as unplaced, never put at a made-up spot."""
from __future__ import annotations

import json
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Optional

_FILE = Path(__file__).with_name("geo_places.json")


def norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower().strip()
    return " ".join(s.replace("-", " ").replace("'", " ").replace(".", " ").split())


@lru_cache(maxsize=1)
def _table() -> dict:
    try:
        return json.loads(_FILE.read_text())
    except FileNotFoundError:
        return {"countries": {}, "capitals": {}, "places": {}}


def warm() -> int:
    """Load the table now (at start-up) so the first dashboard request does not pay for it."""
    return len(_table()["places"])


def iso(country: Optional[str]) -> Optional[str]:
    return _table()["countries"].get(norm(country)) if country else None


def city(country: Optional[str], name: Optional[str]) -> Optional[tuple[float, float, str]]:
    """(lat, lon, display name) or None."""
    code = iso(country)
    if not code or not name:
        return None
    hit = _table()["places"].get(f"{code}|{norm(name)}")
    return (hit[0], hit[1], hit[2]) if hit else None


def capital(country: Optional[str]) -> Optional[tuple[float, float]]:
    code = iso(country)
    hit = _table()["capitals"].get(code) if code else None
    return (hit[0], hit[1]) if hit else None
