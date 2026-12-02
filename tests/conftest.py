from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ca_sales_tax import GeocodeMatch

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> Any:
    """A recorded response from the real service (see tests/fixtures/README.md)."""
    return json.loads((FIXTURES / name).read_text())


def point_response(*infos: tuple[str, str, str | None, str, str]) -> dict[str, Any]:
    """A CDTFA by-point body. Each info is (rate, jurisdiction, city, county, tac)."""
    return {
        "taxRateInfo": [
            {"rate": float(r), "jurisdiction": j, "city": c or "UNINCORPORATED", "county": co, "tac": t}
            for r, j, c, co, t in infos
        ],
        "geocodeInfo": {"bufferDistance": 50},
    }


class FakeGeocoder:
    def __init__(self, match: GeocodeMatch | None = None, error: Exception | None = None) -> None:
        self.match, self.error = match, error
        self.calls: list[tuple[str, str | None, str | None]] = []

    def geocode(
        self, street: str, city: str | None, zip_code: str | None, state: str = "CA"
    ) -> GeocodeMatch | None:
        self.calls.append((street, city, zip_code))
        if self.error:
            raise self.error
        return self.match


class AsyncFakeGeocoder(FakeGeocoder):
    async def geocode(  # type: ignore[override]
        self, street: str, city: str | None, zip_code: str | None, state: str = "CA"
    ) -> GeocodeMatch | None:
        return FakeGeocoder.geocode(self, street, city, zip_code, state)


EAST_LA = GeocodeMatch(
    latitude=34.033421039563,
    longitude=-118.160843082858,
    matched_address="4801 E 3RD ST, LOS ANGELES, CA, 90022",
    state="CA",
    zip_code="90022",
    county="Los Angeles",
    place=None,
    postal_city="LOS ANGELES",
)

SACRAMENTO = GeocodeMatch(
    latitude=38.581435716073,
    longitude=-121.492898951185,
    matched_address="1001 I ST, SACRAMENTO, CA, 95814",
    state="CA",
    zip_code="95814",
    county="Sacramento",
    place="Sacramento",
    postal_city="SACRAMENTO",
)


@pytest.fixture
def east_la() -> GeocodeMatch:
    return EAST_LA


@pytest.fixture
def sacramento() -> GeocodeMatch:
    return SACRAMENTO
