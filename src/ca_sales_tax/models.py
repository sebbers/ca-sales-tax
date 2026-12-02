"""Result types shared by the lookup, the API client and the offline table."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum


class Source(str, Enum):
    """Where a rate came from."""

    API_POINT = "api_point"
    """CDTFA rate lookup by coordinates (after geocoding the address)."""
    API_ADDRESS = "api_address"
    """CDTFA rate lookup by address, using CDTFA's own geocoder."""
    TABLE = "table"
    """CDTFA's published city/county rate table, bundled with the package."""


class Flag(str, Enum):
    """Reasons to double-check a result. A result can carry several flags."""

    ZIP_MISMATCH = "zip_mismatch"
    """The matched address has a different ZIP code from the one given."""
    LOW_CONFIDENCE = "low_confidence"
    """The geocoder was not confident in its match."""
    JURISDICTION_DISAGREEMENT = "jurisdiction_disagreement"
    """The geocoder and CDTFA disagree on the city, or on whether the address is in a city at all."""
    POSTAL_CITY_DIFFERS = "postal_city_differs"
    """The mailing city is not the taxing jurisdiction (e.g. a 'Los Angeles' address in unincorporated
    East Los Angeles). Not an error; this is often why a naive city lookup is wrong."""
    APPROXIMATE = "approximate"
    """From the published city/county table. Special districts that cover part of a city or
    county are not in that table, so the true rate can differ."""


@dataclass(frozen=True)
class Jurisdiction:
    """One taxing jurisdiction and its combined rate."""

    rate: Decimal
    """Combined state, county, city and district rate, e.g. Decimal('0.0875')."""
    name: str
    """CDTFA's jurisdiction name, e.g. 'SACRAMENTO' or 'UNINCORPORATED AREA-LOS ANGELES'."""
    county: str
    city: str | None
    """The incorporated city, or None for an unincorporated area."""
    tax_area_code: str | None = None
    """CDTFA's tax area code (TAC), used when filing. None for table results."""

    @property
    def unincorporated(self) -> bool:
        return self.city is None


class AmbiguousRateError(Exception):
    """The location sits on a boundary and more than one rate may apply."""

    def __init__(self, candidates: tuple[Jurisdiction, ...]) -> None:
        self.candidates = candidates
        listed = ", ".join(f"{c.name} {c.rate}" for c in candidates)
        super().__init__(f"{len(candidates)} jurisdictions match this location: {listed}")


@dataclass(frozen=True)
class RateResult:
    candidates: tuple[Jurisdiction, ...]
    source: Source
    flags: frozenset[Flag] = frozenset()
    matched_address: str | None = None
    latitude: float | None = None
    longitude: float | None = None

    @property
    def ambiguous(self) -> bool:
        return len(self.candidates) > 1

    @property
    def jurisdiction(self) -> Jurisdiction:
        """The single matching jurisdiction. Raises AmbiguousRateError if there is more than one."""
        if self.ambiguous:
            raise AmbiguousRateError(self.candidates)
        return self.candidates[0]

    @property
    def rate(self) -> Decimal:
        """The single applicable rate. Raises AmbiguousRateError if there is more than one."""
        return self.jurisdiction.rate

    @property
    def max_rate(self) -> Decimal:
        """The highest candidate rate, for callers who choose to resolve ambiguity conservatively."""
        return max(c.rate for c in self.candidates)

    @property
    def verified(self) -> bool:
        """True when the rate came from CDTFA for one location with nothing to double-check."""
        return (
            self.source is not Source.TABLE
            and not self.ambiguous
            and not (self.flags - {Flag.POSTAL_CITY_DIFFERS})
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "rate": str(self.candidates[0].rate) if not self.ambiguous else None,
            "max_rate": str(self.max_rate),
            "verified": self.verified,
            "source": self.source.value,
            "flags": sorted(f.value for f in self.flags),
            "matched_address": self.matched_address,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "candidates": [
                {
                    "rate": str(c.rate),
                    "jurisdiction": c.name,
                    "county": c.county,
                    "city": c.city,
                    "tax_area_code": c.tax_area_code,
                }
                for c in self.candidates
            ],
        }


@dataclass(frozen=True)
class GeocodeMatch:
    """An address matched by a geocoder, with the places it falls in."""

    latitude: float
    longitude: float
    matched_address: str
    state: str
    """Two-letter state code."""
    zip_code: str | None
    county: str | None
    """County name without the word 'County', e.g. 'Los Angeles'."""
    place: str | None
    """The incorporated city the point is in, or None if it is unincorporated. Without the
    'city' / 'town' suffix, e.g. 'Sacramento'."""
    postal_city: str | None = None
    extra: dict[str, object] = field(default_factory=dict, compare=False, repr=False)
