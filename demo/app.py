"""Demo web app for ca-sales-tax: look up an address or click the map.

Run locally:

    uv run --group demo uvicorn demo.app:app --reload

The page is static (demo/static). This app serves it and a small JSON API that wraps the
package. Boundaries come from CDTFA's public sales-tax jurisdiction layer, so the map can
shade the area a rate applies to and check it against the rate's tax area code.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ca_sales_tax import (
    AddressNotFoundError,
    CdtfaError,
    InvalidAddressError,
    NotInCaliforniaError,
    ServiceUnavailableError,
    TaxRateLookup,
    __version__,
    refund_tax,
    round_cents,
    tax,
)
from ca_sales_tax._http import USER_AGENT

STATIC = Path(__file__).parent / "static"
BOUNDARY_URL = (
    "https://services6.arcgis.com/snwvZ3EmaoXJiugR/arcgis/rest/services/"
    "City_and_County_Boundary_Line_Changes/FeatureServer/0/query"
)
# Rough bounding box of California, to keep map clicks from wandering into other states.
CA_LAT = (32.4, 42.1)
CA_LNG = (-124.6, -114.0)
RATE_LIMIT = 30  # requests per minute per client, to be gentle with the public services

app = FastAPI(title="ca-sales-tax demo", version=__version__, docs_url=None, redoc_url=None)
# The heatmap file is ~1.8 MB of GeoJSON and compresses to a fifth of that.
app.add_middleware(GZipMiddleware, minimum_size=1024)
lookup = TaxRateLookup(fallback=True)
http = httpx.Client(timeout=20.0, headers={"User-Agent": USER_AGENT})

_hits: dict[str, deque[float]] = defaultdict(deque)
_hits_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    # Fly.io puts the real client address in Fly-Client-IP.
    return request.headers.get("fly-client-ip") or (request.client.host if request.client else "unknown")


@app.middleware("http")
async def revalidate_pages(request: Request, call_next: Any) -> Any:
    """Make browsers check for a newer page, script or data file on every visit.

    Without this, browsers reuse a cached app.js after a deploy and miss new features.
    The ETag check makes an unchanged file a cheap 304. Vendored libraries never change
    in place, so they keep normal caching.
    """
    response = await call_next(request)
    path = request.url.path
    if path == "/" or (path.startswith("/static/") and not path.startswith("/static/vendor/")):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.middleware("http")
async def rate_limit(request: Request, call_next: Any) -> Any:
    if request.url.path.startswith("/api/"):
        now = time.monotonic()
        with _hits_lock:
            q = _hits[_client_ip(request)]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= RATE_LIMIT:
                return JSONResponse(
                    {"error": "rate_limited", "message": "Too many lookups; try again in a minute."}, 429
                )
            q.append(now)
    return await call_next(request)


def _error(status: int, code: str, message: str, **extra: object) -> HTTPException:
    return HTTPException(status, {"error": code, "message": message, **extra})


@app.get("/api/lookup")
def api_lookup(
    street: str = Query(min_length=1, max_length=200),
    city: str | None = Query(None, max_length=100),
    zip: str | None = Query(None, max_length=10),
) -> dict[str, object]:
    try:
        result = lookup.address(street, city or None, zip or None)
    except InvalidAddressError as e:
        raise _error(422, "invalid_address", str(e)) from e
    except AddressNotFoundError as e:
        guess = e.cdtfa_guess.to_dict() if e.cdtfa_guess else None
        raise _error(422, "address_not_found", str(e), cdtfa_guess=guess) from e
    except NotInCaliforniaError as e:
        raise _error(422, "not_in_california", str(e)) from e
    except ServiceUnavailableError as e:
        raise _error(503, "service_unavailable", str(e)) from e
    except CdtfaError as e:
        raise _error(502, "cdtfa_error", str(e)) from e
    return result.to_dict()


def _check_ca(lat: float, lng: float) -> None:
    if not (CA_LAT[0] <= lat <= CA_LAT[1] and CA_LNG[0] <= lng <= CA_LNG[1]):
        raise _error(422, "not_in_california", "That point is outside California.")


@app.get("/api/point")
def api_point(lat: float = Query(ge=-90, le=90), lng: float = Query(ge=-180, le=180)) -> dict[str, object]:
    _check_ca(lat, lng)
    try:
        result = lookup.point(lat, lng)
    except ServiceUnavailableError as e:
        raise _error(503, "service_unavailable", str(e)) from e
    except (CdtfaError, InvalidAddressError) as e:
        raise _error(422, "no_rate", str(e)) from e
    return result.to_dict()


def _query_boundaries(**params: str) -> list[dict[str, Any]]:
    resp = http.get(
        BOUNDARY_URL,
        params={
            "outFields": "CITY,COUNTY,CDTFA_ID",
            "outSR": "4326",
            "geometryPrecision": "5",
            "maxAllowableOffset": "0.0002",  # simplify to ~20 m; plenty for display
            "f": "geojson",
            **params,
        },
    )
    resp.raise_for_status()
    features: list[dict[str, Any]] = resp.json().get("features") or []
    return features


@lru_cache(maxsize=256)
def _city_pieces(cdtfa_id: str) -> list[dict[str, Any]]:
    """Every polygon of an incorporated city (some cities are several separate pieces)."""
    if not cdtfa_id.isdigit():
        return []
    return _query_boundaries(where=f"CDTFA_ID='{cdtfa_id}'")


@lru_cache(maxsize=512)
def _boundary(lat: float, lng: float) -> dict[str, object] | None:
    features = _query_boundaries(
        geometry=f"{lng},{lat}",
        geometryType="esriGeometryPoint",
        inSR="4326",
        spatialRel="esriSpatialRelIntersects",
    )
    if not features:
        return None
    props = features[0].get("properties") or {}
    cdtfa_id = str(props.get("CDTFA_ID") or "")
    city = props.get("CITY")
    unincorporated = (city or "").lower() == "unincorporated"
    # A city is drawn whole. An unincorporated county area can be over a hundred pieces,
    # so only the piece containing the point is drawn.
    pieces = features[:1] if unincorporated else (_city_pieces(cdtfa_id) or features[:1])
    return {
        "cdtfa_id": cdtfa_id,
        "city": None if unincorporated else city,
        "county": props.get("COUNTY"),
        "geometry": {"type": "FeatureCollection", "features": pieces},
    }


@app.get("/api/boundary")
def api_boundary(lat: float = Query(ge=-90, le=90), lng: float = Query(ge=-180, le=180)) -> dict[str, object]:
    _check_ca(lat, lng)
    try:
        # Round to ~1 m so repeated lookups of the same spot hit the cache.
        found = _boundary(round(lat, 5), round(lng, 5))
    except (httpx.HTTPError, ValueError) as e:
        raise _error(503, "service_unavailable", "The boundary service is unavailable.") from e
    if found is None:
        raise _error(404, "no_boundary", "No tax jurisdiction boundary at that point.")
    return found


@app.get("/api/calc")
def api_calc(
    rate: str = Query(max_length=12),
    amount: str = Query(max_length=16),
    refund: str | None = Query(None, max_length=16),
) -> dict[str, str]:
    """Tax on a sale, and optionally the tax to return with a partial refund of it."""
    try:
        sale_tax = tax(amount, rate)
        out = {"tax": str(sale_tax), "total": str(round_cents(amount) + sale_tax)}
        if refund:
            out["refund_tax"] = str(refund_tax(sale_amount=amount, sale_tax=sale_tax, refund_amount=refund))
    except (ValueError, TypeError, ArithmeticError) as e:
        raise _error(422, "invalid_amount", str(e)) from e
    return out


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
