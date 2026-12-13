"""Join CDTFA's jurisdiction boundaries to its published rate table, for the demo's heatmap.

The boundary layer has one polygon per piece of a jurisdiction: an incorporated city, or a
piece of a county's unincorporated area (``CITY == "Unincorporated"``). The rate table lists
each city and county by name. A city polygon gets its city's rate; an unincorporated piece gets
its county's unincorporated rate. Anything that doesn't match keeps ``rate: null`` and is drawn
as "no data".

``scripts/build_heatmap.py`` fetches the layer and calls :func:`build`; this module does no I/O
so the join can be tested on its own.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from ca_sales_tax.table import NotInTableError, RateTable, normalize

BASE_RATE = Decimal("0.0725")  # the statewide rate: the lowest any place can be
BIN_STEP = Decimal("0.005")


def _county_name(county: str) -> str:
    c = county.strip()
    return c[: -len(" County")] if c.lower().endswith(" county") else c


def _city_rate(table: RateTable, city: str, county: str) -> Decimal:
    """A city's rate. The layer sometimes shortens a name ("Angels" for "Angels Camp",
    "California" for "California City"), so if there's no exact match, accept the one city in
    the same county whose table name starts with the layer's name."""
    try:
        return table.city(city, county).candidates[0].rate
    except NotInTableError:
        prefix = normalize(city) + " "
        county_key = normalize(county)
        hits = [
            r
            for r in table.rows
            if r.kind == "city"
            and r.rate is not None
            and normalize(r.county) == county_key
            and normalize(r.location).startswith(prefix)
        ]
        if len(hits) != 1:
            raise
        assert hits[0].rate is not None
        return hits[0].rate


def join_one(props: dict[str, Any], table: RateTable) -> dict[str, Any]:
    """The heatmap properties for one boundary polygon: name, county, kind, rate (or None)."""
    county = _county_name(str(props.get("COUNTY") or ""))
    city = str(props.get("CITY") or "").strip()
    unincorporated = city.lower() == "unincorporated" or not city
    rate: Decimal | None
    try:
        if unincorporated:
            rate = table.unincorporated(county).candidates[0].rate
        else:
            rate = _city_rate(table, city, county)
    except NotInTableError:
        rate = None
    return {
        "name": f"Unincorporated {county} County" if unincorporated else city,
        "county": county,
        "kind": "unincorporated" if unincorporated else "city",
        "id": str(props.get("CDTFA_ID") or ""),
        "rate": None if rate is None else str(rate),
    }


def bins(rates: list[Decimal]) -> list[str]:
    """Bin edges from the statewide 7.25% up past the highest rate, in half-point steps.

    The first bin starts at 7.25% and ends at 8%, so later edges land on round numbers. The
    last edge is above the highest rate, so every rate falls in ``[edges[i], edges[i+1])``.
    """
    top = max(rates, default=BASE_RATE)
    edges = [BASE_RATE, Decimal("0.08")]
    while edges[-1] <= top:
        edges.append(edges[-1] + BIN_STEP)
    return [str(e.normalize()) for e in edges]


def _round_coords(coords: Any, places: int) -> Any:
    if isinstance(coords, list) and coords and isinstance(coords[0], (int, float)):
        return [round(c, places) for c in coords]
    return [_round_coords(c, places) for c in coords]


def build(
    features: list[dict[str, Any]],
    table: RateTable,
    *,
    boundaries_as_of: str | None = None,
    places: int = 4,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The heatmap GeoJSON, plus the properties of every polygon that didn't join."""
    out: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for f in features:
        geom = f.get("geometry")
        if not geom or not geom.get("coordinates"):
            continue
        props = join_one(f.get("properties") or {}, table)
        if props["rate"] is None:
            missing.append(props)
        out.append(
            {
                "type": "Feature",
                "properties": props,
                "geometry": {"type": geom["type"], "coordinates": _round_coords(geom["coordinates"], places)},
            }
        )
    rates = [Decimal(f["properties"]["rate"]) for f in out if f["properties"]["rate"] is not None]
    meta = {
        "rates_as_of": table.effective.isoformat(),
        "boundaries_as_of": boundaries_as_of,
        "bins": bins(rates),
        "min_rate": str(min(rates)) if rates else None,
        "max_rate": str(max(rates)) if rates else None,
        "polygons": len(out),
        "unjoined": len(missing),
        "source": "CDTFA City_and_County_Boundary_Line_Changes layer; CDTFA city and county rate table",
    }
    return {"type": "FeatureCollection", "metadata": meta, "features": out}, missing
