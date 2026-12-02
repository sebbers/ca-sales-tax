"""CDTFA's published city and county rate tables, bundled with the package.

CDTFA publishes a table each time rates change. It lists every incorporated city and every
county; for most counties the county row is the rate in its unincorporated area. A few
counties have no single county-wide rate and instead list a separate
"<Name> County Unincorporated Area" row.

The table can't place an address: a mailing city is often not the taxing jurisdiction, and
special districts that cover only part of a city or county aren't listed. Results from here
are flagged ``APPROXIMATE``; use them as a fallback, or when you already know the city.
"""

from __future__ import annotations

import csv
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import cache
from importlib import resources

from .models import Flag, Jurisdiction, RateResult, Source

_FILE_RE = re.compile(r"^rates-(\d{4}-\d{2}-\d{2})\.csv$")


class NotInTableError(LookupError):
    """No row in the rate table matches the name given."""


def normalize(name: str) -> str:
    """Normalize a place name for matching: case, accents, punctuation, spacing, 'Saint'/'St.'."""
    n = unicodedata.normalize("NFKD", name)
    n = "".join(ch for ch in n if not unicodedata.combining(ch)).casefold().strip()
    n = re.sub(r"[.,'\u2019]", "", n)
    n = re.sub(r"[\s-]+", " ", n)
    n = re.sub(r"^(city|town) of ", "", n)
    return re.sub(r"^saint ", "st ", n)


def _county_key(county: str) -> str:
    c = normalize(county)
    return re.sub(r" county$", "", c)


@dataclass(frozen=True)
class _Row:
    location: str
    rate: Decimal | None
    county: str
    kind: str  # "city" | "county"


@dataclass(frozen=True)
class RateTable:
    effective: date
    rows: tuple[_Row, ...]

    @classmethod
    def editions(cls) -> list[date]:
        """Effective dates of the bundled tables, oldest first."""
        return sorted(_editions())

    @classmethod
    def load(cls, on: date | None = None) -> RateTable:
        """The table in effect on ``on`` (default: today)."""
        on = on or date.today()
        dates = [d for d in cls.editions() if d <= on]
        if not dates:
            raise LookupError(
                f"no bundled rate table is in effect on {on}; the oldest is {cls.editions()[0]}"
            )
        return _load(dates[-1])

    def city(self, name: str, county: str | None = None) -> RateResult:
        """The rate for an incorporated city, by name."""
        key = normalize(name)
        for row in self.rows:
            if row.kind == "city" and normalize(row.location) == key:
                if county is not None and _county_key(county) != _county_key(row.county):
                    continue
                assert row.rate is not None
                return self._result(Jurisdiction(row.rate, row.location.upper(), row.county, row.location))
        raise NotInTableError(f"{name!r} is not an incorporated city in the {self.effective} table")

    def unincorporated(self, county: str) -> RateResult:
        """The rate in the unincorporated area of a county."""
        key = _county_key(county)
        county_rows = [r for r in self.rows if r.kind == "county" and _county_key(r.county) == key]
        if not county_rows:
            raise NotInTableError(f"{county!r} is not a California county")
        specific = [r for r in county_rows if r.location.lower().endswith("unincorporated area")]
        row = specific[0] if specific else next(r for r in county_rows if r.rate is not None)
        assert row.rate is not None
        name = f"UNINCORPORATED AREA-{row.county.upper()}"
        return self._result(Jurisdiction(row.rate, name, row.county, None))

    def place(self, county: str, city: str | None) -> RateResult:
        """The rate for a place a geocoder found: a city, or (``city=None``) unincorporated."""
        return self.city(city, county) if city else self.unincorporated(county)

    def _result(self, j: Jurisdiction) -> RateResult:
        return RateResult(candidates=(j,), source=Source.TABLE, flags=frozenset({Flag.APPROXIMATE}))


@cache
def _editions() -> dict[date, str]:
    out: dict[date, str] = {}
    for entry in resources.files("ca_sales_tax").joinpath("data").iterdir():
        m = _FILE_RE.match(entry.name)
        if m:
            out[date.fromisoformat(m.group(1))] = entry.name
    return out


@cache
def _load(effective: date) -> RateTable:
    name = _editions()[effective]
    text = resources.files("ca_sales_tax").joinpath("data").joinpath(name).read_text(encoding="utf-8")
    rows = tuple(
        _Row(r["location"], Decimal(r["rate"]) if r["rate"] else None, r["county"], r["type"])
        for r in csv.DictReader(text.splitlines())
    )
    return RateTable(effective, rows)
