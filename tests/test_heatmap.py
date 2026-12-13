from __future__ import annotations

import gzip
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from ca_sales_tax.table import RateTable
from demo.heatmap import bins, build, join_one

STATIC = Path(__file__).resolve().parent.parent / "demo" / "static"
TABLE = RateTable.load(date(2026, 10, 1))


def props(city: str, county: str, cdtfa_id: str = "00000") -> dict[str, Any]:
    return {"CITY": city, "COUNTY": county, "CDTFA_ID": cdtfa_id}


def square(x: float, y: float) -> dict[str, Any]:
    ring = [[x, y], [x + 0.1, y], [x + 0.1, y + 0.1], [x, y]]
    return {"type": "Polygon", "coordinates": [[[round(a + 1e-7, 7) for a in p] for p in ring]]}


@pytest.mark.parametrize(
    ("city", "county", "name", "rate"),
    [
        ("West Hollywood", "Los Angeles County", "West Hollywood", "0.11"),
        ("Unincorporated", "Los Angeles County", "Unincorporated Los Angeles County", "0.1025"),
        # A county whose county row has no rate: the "Unincorporated Area" row is used.
        ("Unincorporated", "Kern County", "Unincorporated Kern County", "0.0825"),
        # Names the layer shortens: matched to the one city in that county that starts with them.
        ("Angels", "Calaveras County", "Angels", "0.0875"),
        ("California", "Kern County", "California", "0.0825"),
        # Accents and case don't matter.
        ("LA CANADA FLINTRIDGE", "Los Angeles County", "LA CANADA FLINTRIDGE", "0.11"),
    ],
)
def test_join_one(city: str, county: str, name: str, rate: str) -> None:
    p = join_one(props(city, county, "19054"), TABLE)
    assert p["name"] == name and p["id"] == "19054"
    assert p["county"] == county.removesuffix(" County")
    assert p["kind"] == ("unincorporated" if city == "Unincorporated" else "city")
    assert p["rate"] == rate


def test_join_one_rates_match_the_table() -> None:
    assert join_one(props("West Hollywood", "Los Angeles County"), TABLE)["rate"] == str(
        TABLE.city("West Hollywood").candidates[0].rate
    )


@pytest.mark.parametrize(
    ("city", "county"),
    [
        ("Atlantis", "Los Angeles County"),  # no such city
        ("West Hollywood", "Kern County"),  # right name, wrong county
        ("San", "Los Angeles County"),  # a prefix that fits more than one city
        ("Unincorporated", "Nowhere County"),
        ("", ""),
    ],
)
def test_join_one_no_match(city: str, county: str) -> None:
    assert join_one(props(city, county), TABLE)["rate"] is None


def test_bins() -> None:
    assert bins([Decimal("0.0725"), Decimal("0.1175")]) == [
        "0.0725", "0.08", "0.085", "0.09", "0.095", "0.1", "0.105", "0.11", "0.115", "0.12",
    ]  # fmt: skip
    # The top edge is always above the highest rate, even when that rate is on an edge.
    assert bins([Decimal("0.085")]) == ["0.0725", "0.08", "0.085", "0.09"]
    assert bins([]) == ["0.0725", "0.08"]


def test_build() -> None:
    features: list[dict[str, Any]] = [
        {
            "properties": props("West Hollywood", "Los Angeles County", "19054"),
            "geometry": square(-118.4, 34),
        },
        {"properties": props("Unincorporated", "Kern County", "15998"), "geometry": square(-119, 35)},
        {"properties": props("Atlantis", "Los Angeles County", "19999"), "geometry": square(-118, 34)},
        {"properties": props("Nowhere", "Kern County"), "geometry": None},  # no shape: dropped
        {"properties": props("Nowhere", "Kern County"), "geometry": {"type": "Polygon", "coordinates": []}},
    ]
    geojson, missing = build(features, TABLE, boundaries_as_of="2026-12-10")
    meta = geojson["metadata"]
    assert meta["rates_as_of"] == "2026-10-01" and meta["boundaries_as_of"] == "2026-12-10"
    assert meta["polygons"] == 3 and meta["unjoined"] == 1
    assert meta["min_rate"] == "0.0825" and meta["max_rate"] == "0.11"
    assert meta["bins"][0] == "0.0725" and Decimal(meta["bins"][-1]) > Decimal("0.11")
    assert [m["name"] for m in missing] == ["Atlantis"]
    assert [f["properties"]["rate"] for f in geojson["features"]] == ["0.11", "0.0825", None]
    # Coordinates are rounded to 4 places (about 10 m) to keep the file small.
    assert geojson["features"][0]["geometry"]["coordinates"][0][0] == [-118.4, 34.0]


def test_shipped_file() -> None:
    """The committed heatmap file: every polygon joined, and small enough to send."""
    text = (STATIC / "heatmap.geojson").read_text(encoding="utf-8")
    data = json.loads(text)
    meta = data["metadata"]
    assert meta["unjoined"] == 0 and meta["polygons"] == len(data["features"]) > 1000
    assert all(f["properties"]["rate"] is not None for f in data["features"])
    assert date.fromisoformat(meta["rates_as_of"]) in RateTable.editions()
    assert len(gzip.compress(text.encode())) < 1_000_000
    assert "heatmap.geojson" in (STATIC / "app.js").read_text(encoding="utf-8")
