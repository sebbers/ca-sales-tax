"""Geocoders: turn an address into coordinates and the places it falls in.

The lookup geocodes every address itself before asking CDTFA for a rate, for two reasons:

1. **Rejecting bad addresses.** CDTFA's own geocoder matches made-up addresses to real
   ones elsewhere. A strict geocoder that returns no match is the safer answer.
2. **A second opinion.** The Census geocoder also says whether the point is inside an
   incorporated city. The lookup compares that with CDTFA's jurisdiction and flags any
   disagreement.

The default is the US Census Bureau geocoder: free, no API key, and public-domain data.
Its street data lags new construction, so a brand-new subdivision may not match. Plug in
any geocoder by implementing the ``Geocoder`` protocol; set ``county`` and ``place`` to
``None`` if yours doesn't provide them, and the lookup skips the cross-check.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

import httpx

from . import _http
from .models import GeocodeMatch

CENSUS_URL = "https://geocoding.geo.census.gov/geocoder/geographies/address"
_LAYERS = "Counties,Incorporated Places,States"


@runtime_checkable
class Geocoder(Protocol):
    def geocode(
        self, street: str, city: str | None, zip_code: str | None, state: str = "CA"
    ) -> GeocodeMatch | None:
        """Return the best match, or None if the address can't be matched."""
        ...


@runtime_checkable
class AsyncGeocoder(Protocol):
    async def geocode(
        self, street: str, city: str | None, zip_code: str | None, state: str = "CA"
    ) -> GeocodeMatch | None: ...


def _params(street: str, city: str | None, zip_code: str | None, state: str) -> dict[str, str]:
    params = {
        "street": street.strip(),
        "state": state,
        "benchmark": "Public_AR_Current",
        "vintage": "Current_Current",
        "layers": _LAYERS,
        "format": "json",
    }
    if city:
        params["city"] = city.strip()
    if zip_code:
        params["zip"] = zip_code.strip()
    return params


def _first(geographies: dict[str, Any], layer: str) -> dict[str, Any] | None:
    items = geographies.get(layer) or []
    return items[0] if items else None


def parse_census(resp: httpx.Response) -> GeocodeMatch | None:
    if resp.status_code == 400:
        return None  # Census answers 400 to input it can't parse, e.g. a missing street
    if resp.status_code != 200:
        raise _http.ServiceUnavailableError(f"Census geocoder returned HTTP {resp.status_code}")
    try:
        matches = resp.json()["result"]["addressMatches"]
    except (ValueError, KeyError, TypeError) as e:
        raise _http.ServiceUnavailableError("Census geocoder returned an unexpected body") from e
    if not matches:
        return None
    m = matches[0]
    geos: dict[str, Any] = m.get("geographies") or {}
    comps: dict[str, Any] = m.get("addressComponents") or {}
    state = _first(geos, "States")
    county = _first(geos, "Counties")
    place = _first(geos, "Incorporated Places")
    return GeocodeMatch(
        latitude=float(m["coordinates"]["y"]),
        longitude=float(m["coordinates"]["x"]),
        matched_address=str(m.get("matchedAddress", "")),
        state=str((state or {}).get("STUSAB") or comps.get("state") or ""),
        zip_code=comps.get("zip") or None,
        county=(county or {}).get("BASENAME"),
        # Census lists a point inside a city under "Incorporated Places"; no entry means
        # unincorporated. BASENAME drops the "city"/"town" suffix that NAME carries.
        place=(place or {}).get("BASENAME"),
        postal_city=comps.get("city") or None,
        extra={"match_count": len(matches)},
    )


class CensusGeocoder:
    """US Census Bureau geocoder (synchronous)."""

    def __init__(
        self,
        *,
        url: str = CENSUS_URL,
        timeout: float = 20.0,
        retries: int = 2,
        backoff: float = 0.5,
        http: httpx.Client | None = None,
    ) -> None:
        self.url, self.retries, self.backoff = url, retries, backoff
        self._owns = http is None
        self._http = http or httpx.Client(timeout=timeout, headers={"User-Agent": _http.USER_AGENT})

    def geocode(
        self, street: str, city: str | None, zip_code: str | None, state: str = "CA"
    ) -> GeocodeMatch | None:
        resp = _http.get(
            self._http,
            self.url,
            _params(street, city, zip_code, state),
            retries=self.retries,
            backoff=self.backoff,
            service="Census geocoder",
        )
        return parse_census(resp)

    def close(self) -> None:
        if self._owns:
            self._http.close()


class AsyncCensusGeocoder:
    """US Census Bureau geocoder (asynchronous)."""

    def __init__(
        self,
        *,
        url: str = CENSUS_URL,
        timeout: float = 20.0,
        retries: int = 2,
        backoff: float = 0.5,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.url, self.retries, self.backoff = url, retries, backoff
        self._owns = http is None
        self._http = http or httpx.AsyncClient(timeout=timeout, headers={"User-Agent": _http.USER_AGENT})

    async def geocode(
        self, street: str, city: str | None, zip_code: str | None, state: str = "CA"
    ) -> GeocodeMatch | None:
        resp = await _http.aget(
            self._http,
            self.url,
            _params(street, city, zip_code, state),
            retries=self.retries,
            backoff=self.backoff,
            service="Census geocoder",
        )
        return parse_census(resp)

    async def aclose(self) -> None:
        if self._owns:
            await self._http.aclose()
