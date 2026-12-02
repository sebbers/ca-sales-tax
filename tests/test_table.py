from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from ca_sales_tax import Flag, NotInTableError, RateTable, Source
from ca_sales_tax.table import normalize


def test_editions_are_bundled() -> None:
    assert date(2026, 10, 1) in RateTable.editions()
    assert date(2027, 1, 1) in RateTable.editions()


def test_picks_the_edition_in_effect() -> None:
    assert RateTable.load(date(2026, 12, 31)).effective == date(2026, 10, 1)
    assert RateTable.load(date(2027, 1, 1)).effective == date(2027, 1, 1)
    with pytest.raises(LookupError):
        RateTable.load(date(2020, 1, 1))


def test_rate_change_between_editions() -> None:
    # Bell's rate rises on 2027-01-01.
    assert RateTable.load(date(2026, 12, 31)).city("Bell").rate == Decimal("0.1025")
    assert RateTable.load(date(2027, 1, 1)).city("Bell").rate == Decimal("0.1125")


def test_city_lookup_is_forgiving_about_spelling() -> None:
    table = RateTable.load(date(2026, 10, 1))
    assert table.city("st helena").rate == table.city("Saint Helena").rate == Decimal("0.0825")
    assert table.city("  SACRAMENTO ").rate == Decimal("0.0875")
    assert table.city("City of Sacramento").rate == Decimal("0.0875")


def test_city_results_are_flagged_approximate() -> None:
    result = RateTable.load(date(2026, 10, 1)).city("Sacramento")
    assert result.source is Source.TABLE
    assert Flag.APPROXIMATE in result.flags
    assert not result.verified


def test_unknown_city_and_wrong_county() -> None:
    table = RateTable.load(date(2026, 10, 1))
    with pytest.raises(NotInTableError):
        table.city("Marina del Rey")  # a mailing city, not an incorporated one
    with pytest.raises(NotInTableError):
        table.city("Sacramento", county="Yolo")


def test_unincorporated_counties() -> None:
    table = RateTable.load(date(2026, 10, 1))
    la = table.unincorporated("Los Angeles County")
    assert la.rate == Decimal("0.1025")
    assert la.jurisdiction.unincorporated
    # Kern has no county-wide row, only an "Unincorporated Area" row.
    assert table.unincorporated("Kern").rate == Decimal("0.0825")
    with pytest.raises(NotInTableError):
        table.unincorporated("Atlantis")


def test_place_dispatches_on_city() -> None:
    table = RateTable.load(date(2026, 10, 1))
    assert table.place("Los Angeles", None).jurisdiction.unincorporated
    assert table.place("Los Angeles", "West Hollywood").rate == Decimal("0.11")


def test_normalize() -> None:
    assert normalize("San José") == normalize("san jose")
    assert normalize("La Cañada Flintridge") == "la canada flintridge"
