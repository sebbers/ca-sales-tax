"""Build the demo map's rate heatmap: demo/static/heatmap.geojson.

Fetches every polygon of CDTFA's public jurisdiction boundary layer (simplified by the
server), joins each to the bundled CDTFA city/county rate table, and writes one static GeoJSON
file that the page loads when the heatmap is switched on. Run it again after a new rate table
is added, or when the boundaries change:

    uv run python scripts/build_heatmap.py                    # rates in effect today
    uv run python scripts/build_heatmap.py --on 2027-01-01    # rates in effect on a date

Only httpx (a package dependency) is needed.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ca_sales_tax._http import USER_AGENT  # noqa: E402
from ca_sales_tax.table import RateTable  # noqa: E402
from demo.heatmap import build  # noqa: E402

LAYER = (
    "https://services6.arcgis.com/snwvZ3EmaoXJiugR/arcgis/rest/services/"
    "City_and_County_Boundary_Line_Changes/FeatureServer/0"
)
OUT = ROOT / "demo" / "static" / "heatmap.geojson"
PAGE = 250


def fetch(http: httpx.Client, offset: float) -> list[dict[str, Any]]:
    features: list[dict[str, Any]] = []
    start = 0
    while True:
        resp = http.get(
            f"{LAYER}/query",
            params={
                "where": "1=1",
                "outFields": "CITY,COUNTY,CDTFA_ID",
                "outSR": "4326",
                "geometryPrecision": "4",
                "maxAllowableOffset": str(offset),
                "orderByFields": "OBJECTID",
                "resultOffset": str(start),
                "resultRecordCount": str(PAGE),
                "f": "geojson",
            },
        )
        resp.raise_for_status()
        page: list[dict[str, Any]] = resp.json().get("features") or []
        features += page
        if len(page) < PAGE:
            return features
        start += PAGE


def layer_edited(http: httpx.Client) -> str | None:
    info = http.get(LAYER, params={"f": "json"}).json()
    ms = (info.get("editingInfo") or {}).get("dataLastEditDate")
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).date().isoformat() if ms else None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--on", type=date.fromisoformat, help="use the rate table in effect on this date")
    ap.add_argument(
        "--offset",
        type=float,
        default=0.001,
        help="simplification tolerance in degrees (default 0.001, about 100 m)",
    )
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()

    table = RateTable.load(args.on)
    with httpx.Client(timeout=60.0, headers={"User-Agent": USER_AGENT}) as http:
        features = fetch(http, args.offset)
        edited = layer_edited(http)
    geojson, missing = build(features, table, boundaries_as_of=edited)

    text = json.dumps(geojson, separators=(",", ":"))
    args.out.write_text(text + "\n", encoding="utf-8")
    meta = geojson["metadata"]
    print(f"rates as of {meta['rates_as_of']}, boundaries edited {edited}")
    print(f"{meta['polygons']} polygons, {meta['unjoined']} without a rate")
    for m in missing:
        print(f"  no rate: {m['name']} ({m['county']} County, id {m['id']})")
    raw = len(text.encode())
    print(f"wrote {args.out}: {raw / 1e6:.2f} MB, {len(gzip.compress(text.encode())) / 1e6:.2f} MB gzipped")


if __name__ == "__main__":
    main()
