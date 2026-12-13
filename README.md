# ca-sales-tax

California sales tax rates by street address, checked twice, plus the cent-exact math for
charging and refunding the tax.

**Live demo:** https://ca-sales-tax-demo.fly.dev

```console
$ ca-sales-tax lookup "8500 Sunset Blvd" --city "Los Angeles" --zip 90069
Matched:  8500 W SUNSET BLVD, LOS ANGELES, CA, 90069
Rate:     11%  WEST HOLLYWOOD, LOS ANGELES County  (tax area 19054D990000)
Source:   api_point
Flag:     postal_city_differs
Verified
```

That address has a Los Angeles mailing address, but it is in West Hollywood. Charge the
City of Los Angeles rate (10.25%) and you under-collect by 0.75% on every order shipped
there. California has over 500 local rates, and the mailing city often doesn't tell you
which one applies.

## Why this exists

Built from scratch, based on a problem I've solved at work: charging California sales tax in Digital Anarchy's online store across checkout, renewals, refunds and tax-return reporting, with the rate looked up by street address from CDTFA and a ZIP-code table as the fallback. That work lives in a Node.js backend; this package was a chance to build the rate lookup and the cent-exact tax math again in Python, as a standalone library, with an independent geocoder checking every answer. It contains none of Digital Anarchy's code.

## Demo app

![Demo: an address with a Los Angeles mailing city resolved to West Hollywood, with its boundary shaded on a map](docs/demo.jpg)

Live demo: https://ca-sales-tax-demo.fly.dev

`demo/` has a small web app built on the package. You can search an address or click
anywhere on the map. It shows the rate, the checks behind it, and the boundary of the
jurisdiction, from CDTFA's public
[sales-tax jurisdiction layer](https://services6.arcgis.com/snwvZ3EmaoXJiugR/arcgis/rest/services/City_and_County_Boundary_Line_Changes/FeatureServer/0).
The layer's jurisdiction ID is compared with the rate's tax area code, which gives one more
independent check.

```console
uv run --group demo uvicorn demo.app:app --reload     # http://127.0.0.1:8000
```

The map opens with a rate heatmap: every city with its own district taxes, and each county's
unincorporated area, shaded by its total rate, with a legend and a tooltip on hover or tap.
Switch it off with the "Shade by tax rate" box. Its data is one precomputed file,
`demo/static/heatmap.geojson` (about 1.8 MB, 0.36 MB gzipped), so visitors never call ArcGIS
for it. It joins the boundary layer above to the bundled CDTFA rate table by city and county
name. Rebuild it when a new rate table is added (the next one takes effect 2027-01-01) or the
boundaries change:

```console
uv run python scripts/build_heatmap.py                  # rates in effect today
uv run python scripts/build_heatmap.py --on 2027-01-01  # rates in effect on a date
```

The script reports any polygon whose name didn't match the table; those are drawn grey as
"no data". The heatmap shows city and county rates only, so special districts covering just
part of a city aren't in it. The point lookup still gives the exact rate.

It also deploys to Fly.io as is (`fly.toml`, `demo/Dockerfile`).

## Why another tax lookup

The state's tax agency (CDTFA) runs a free rate API. Calling it directly has traps:

| Trap | What happens | What this package does |
|---|---|---|
| Mailing city ≠ tax jurisdiction | "Los Angeles" addresses can be in West Hollywood, unincorporated East LA, Marina del Rey… | Looks up by location, never by city name. Flags `postal_city_differs` so you can see it happened |
| CDTFA's geocoder is permissive | `1 Nowhere Rd, Fakeville 99999` comes back as a real Bakersfield address with "High" confidence | Geocodes every address independently first (US Census geocoder) and refuses addresses that don't match |
| One opinion only | Nothing confirms CDTFA's answer | Cross-checks CDTFA's jurisdiction against the Census county and city; flags `jurisdiction_disagreement` |
| Boundaries | A point near a city line can fall in two jurisdictions | Returns every candidate; `result.rate` raises `AmbiguousRateError` instead of guessing |
| PO boxes | No location, so no rate | Refused up front with a clear error |
| Outages | Checkout can't wait on a government API | Optional fallback to CDTFA's published city/county table, flagged `approximate` |
| Rounding | Tax per line ≠ tax on the total; partial refunds drift by a cent | Order-level tax allocated to lines; cumulative refund proration that returns exactly what was collected |

## Install

```console
pip install ca-sales-tax
```

Python 3.10+. The only dependency is `httpx`.

## Rate lookup

```python
from ca_sales_tax import TaxRateLookup

with TaxRateLookup() as lookup:
    result = lookup.address("4801 E 3rd St", city="Los Angeles", zip_code="90022")

result.rate                       # Decimal('0.1025')
result.jurisdiction.name          # 'UNINCORPORATED AREA-LOS ANGELES'
result.jurisdiction.tax_area_code # '19998D290000'  (what you report the sale under)
result.verified                   # True
result.flags                      # {Flag.POSTAL_CITY_DIFFERS}
```

How `address()` gets there:

1. Refuse PO boxes.
2. Geocode the address with the Census geocoder. No match means an error, not a guess.
3. Refuse non-California addresses; flag a ZIP code that differs from the one given.
4. Ask CDTFA for the rate at the geocoded point.
5. Compare CDTFA's county and city with the geocoder's, and flag any disagreement.

`result.verified` is `True` when the rate came from CDTFA for a single jurisdiction and
nothing needs a second look. When it's `False`, check `result.flags`:

| Flag | Meaning |
|---|---|
| `zip_mismatch` | The matched address has a different ZIP code from the one given |
| `low_confidence` | The geocoder wasn't confident, or found several matches |
| `jurisdiction_disagreement` | The geocoder and CDTFA disagree on the county or city |
| `approximate` | The rate is from the published table (CDTFA was down), so partial-area districts aren't included |
| `postal_city_differs` | Informational only, and doesn't affect `verified`: the mailing city isn't the taxing jurisdiction |

If the Census geocoder can't match an address (new subdivisions lag behind its street
data), the lookup falls back to CDTFA's own match, but only if that match is
high-confidence and has the ZIP code you gave. Otherwise it raises `AddressNotFoundError`,
which carries CDTFA's guess in `.cdtfa_guess` for you to inspect.

### Options

```python
TaxRateLookup(
    geocoder=MyGeocoder(),   # anything with .geocode(street, city, zip_code, state) -> GeocodeMatch | None
    fallback=True,           # use the published table if CDTFA is unreachable
)
```

There is an async version: `AsyncTaxRateLookup`, `AsyncCdtfaClient`, `AsyncCensusGeocoder`.
`CdtfaClient` gives direct access to CDTFA's two endpoints (`by_point`, `by_address`), with
retries and a ZIP check on address matches.

### Offline table

The package ships CDTFA's published city and county rate tables, one per rate change:

```python
from datetime import date
from ca_sales_tax import RateTable

RateTable.load(date(2027, 1, 1)).city("Bell").rate             # Decimal('0.1125')
RateTable.load(date(2026, 12, 1)).city("Bell").rate            # Decimal('0.1025')
RateTable.load().unincorporated("Kern").rate                   # Decimal('0.0825')
```

Use it for a known city, or for rates that take effect on a future date (the API returns
only today's). It can't place an address, and it leaves out special districts that cover
only part of a city or county, so table results are flagged `approximate`.

## Tax math

All amounts are `Decimal`, `int` or `str`, and floats are refused. Results are rounded
half-up to the cent.

```python
from ca_sales_tax import order_tax, split_inclusive, refund_tax

# Tax the order total, then share it across lines. The lines always add up to the total.
order_tax(["0.05", "0.05", "0.05"], rate="0.10")
# OrderTax(total=Decimal('0.02'), lines=[Decimal('0.01'), Decimal('0.01'), Decimal('0.00')])
# Rounding each line instead would charge 0.03.

# A coupon is spread across lines before tax, since California taxes the discounted price.
order_tax(["60.00", "40.00"], rate="0.10", discount="10.00")

# Split a tax-included price.
split_inclusive("10.88", rate="0.0875")      # Split(price=Decimal('10.00'), tax=Decimal('0.88'))

# Partial refunds: prorated cumulatively, so they always add up to exactly the tax collected.
refund_tax(sale_amount="10.00", sale_tax="0.88", refund_amount="3.33")                               # 0.29
refund_tax(sale_amount="10.00", sale_tax="0.88", refund_amount="6.67", previously_refunded="3.33")   # 0.59
```

Property-based tests (Hypothesis) check these invariants across thousands of random orders
and refund sequences.

## Command line

```console
$ ca-sales-tax lookup "1001 I St" --city Sacramento --zip 95814 [--json] [--fallback]
$ ca-sales-tax point 38.5814 -121.4929
$ ca-sales-tax city "West Hollywood" [--on 2027-01-01]
$ ca-sales-tax city "Los Angeles" --unincorporated
$ ca-sales-tax tax 19.99 5.00 --rate 0.0875 [--discount 2.00]
$ ca-sales-tax refund 3.33 --sale 10.00 --sale-tax 0.88
```

Exit codes: 0 means OK, 2 means bad input or not found, 3 means a rate was found but isn't
verified, and 4 means a service is unavailable.

## Development

```console
uv sync
uv run pytest            # offline, against recorded responses
uv run pytest -m live    # tricky addresses against the real services (tests/live/cases.json)
uv run ruff check . && uv run mypy
```

When CDTFA publishes a new rate table, download it from
[cdtfa.ca.gov/taxes-and-fees/rates.aspx](https://www.cdtfa.ca.gov/taxes-and-fees/rates.aspx)
into `sources/` and run `uv run --group build python scripts/build_rate_table.py`.

## Data and disclaimer

Rates come from the California Department of Tax and Fee Administration's
[rate API and published tables](https://www.cdtfa.ca.gov/taxes-and-fees/rates.aspx), under
the [CDTFA open data terms](https://www.cdtfa.ca.gov/dataportal/policy.htm). Geocoding is by
the [US Census Bureau geocoder](https://geocoding.geo.census.gov/). This project is not
affiliated with either agency.

This is not tax advice. Check results that matter against CDTFA before relying on them.

## How it was built

Written by Claude Code (an AI coding agent) at the direction of Sebastian Roeder, who chose
the scope, the language and the independent-geocoding design.

MIT licensed.
