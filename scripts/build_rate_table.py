"""Convert CDTFA's published rate spreadsheets into the CSVs bundled with the package.

CDTFA posts one workbook per rate change at
https://www.cdtfa.ca.gov/taxes-and-fees/rates.aspx, named like
``SalesTaxRates10-1-26.xlsx``. Download new ones into ``sources/`` and run:

    uv run --group build python scripts/build_rate_table.py

Each workbook becomes ``src/ca_sales_tax/data/rates-YYYY-MM-DD.csv``.
"""

from __future__ import annotations

import csv
import re
import sys
from datetime import date
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "sources"
OUT = ROOT / "src" / "ca_sales_tax" / "data"
NAME_RE = re.compile(r"SalesTaxRates(\d{1,2})-(\d{1,2})-(\d{2})\.xlsx$")
FILLER = "Use the up, down, left, and right arrows"


def effective_date(path: Path) -> date:
    m = NAME_RE.search(path.name)
    if not m:
        raise SystemExit(f"unexpected file name: {path.name}")
    month, day, yy = (int(g) for g in m.groups())
    return date(2000 + yy, month, day)


def rows(path: Path) -> list[dict[str, str]]:
    ws = openpyxl.load_workbook(path, read_only=True).worksheets[0]
    out: list[dict[str, str]] = []
    header_seen = False
    for raw in ws.iter_rows(values_only=True):
        cells = [c for c in raw if c is not None and not (isinstance(c, str) and c.startswith(FILLER))]
        if not cells:
            continue
        if not header_seen:
            header_seen = cells[:4] == ["Location", "Rate", "County", "Type"]
            continue
        location = str(cells[0]).strip()
        if isinstance(cells[1], (int, float)):
            # Format through repr of a rounded float so 0.0775 stays "0.0775".
            rate = f"{round(float(cells[1]), 6):.6f}".rstrip("0")
            county, kind = str(cells[2]).strip(), str(cells[3]).strip()
        else:
            # Counties whose unincorporated area has its own row carry no rate.
            rate = ""
            county, kind = str(cells[1]).strip(), str(cells[2]).strip()
        if kind not in ("City", "County"):
            raise SystemExit(f"{path.name}: unexpected type {kind!r} for {location!r}")
        out.append({"location": location, "rate": rate, "county": county, "type": kind.lower()})
    if not header_seen or len(out) < 500:
        raise SystemExit(f"{path.name}: parsed {len(out)} rows; layout may have changed")
    names = [r["location"].casefold() for r in out]
    if len(names) != len(set(names)):
        raise SystemExit(f"{path.name}: duplicate location names")
    return out


def main() -> int:
    workbooks = sorted(SOURCES.glob("SalesTaxRates*.xlsx"), key=effective_date)
    if not workbooks:
        raise SystemExit(f"no workbooks in {SOURCES}")
    OUT.mkdir(parents=True, exist_ok=True)
    for wb in workbooks:
        target = OUT / f"rates-{effective_date(wb).isoformat()}.csv"
        data = rows(wb)
        with target.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["location", "rate", "county", "type"], lineterminator="\n")
            w.writeheader()
            w.writerows(data)
        print(f"{wb.name} -> {target.relative_to(ROOT)} ({len(data)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
