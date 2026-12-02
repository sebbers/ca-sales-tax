"""Client for CDTFA's public tax rate API.

CDTFA (the California Department of Tax and Fee Administration) offers two lookups:

* by coordinates: the rate for the jurisdiction(s) a point falls in. Near a boundary it
  can return more than one.
* by address: CDTFA geocodes the address itself, then does the same. Its geocoder is
  permissive. It will match a made-up address to a real one elsewhere and still report
  "High" confidence, so this client flags a result whose ZIP code differs from the one given.

Use of the data is subject to CDTFA's terms: https://www.cdtfa.ca.gov/dataportal/policy.htm
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

import httpx

from . import _http
from ._http import ServiceUnavailableError
from .models import Flag, Jurisdiction, RateResult, Source

BASE_URL = "https://services.maps.cdtfa.ca.gov/api/taxrate"
_ZIP_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\b")

__all__ = [
    "AsyncCdtfaClient",
    "CdtfaClient",
    "CdtfaError",
    "InvalidAddressError",
    "ServiceUnavailableError",
]


class CdtfaError(Exception):
    """CDTFA answered, but not with a usable rate."""


class InvalidAddressError(ValueError):
    """The address was rejected before any rate could be found (for example, a PO box)."""


def zip5(value: str | None) -> str | None:
    if not value:
        return None
    m = _ZIP_RE.search(value)
    return m.group(1) if m else None


def _address_params(street: str, city: str | None, zip_code: str | None) -> dict[str, str]:
    params = {"address": street.strip()}
    if city:
        params["city"] = city.strip()
    if zip_code:
        params["zip"] = zip_code.strip()
    return params


def _point_params(latitude: float, longitude: float) -> dict[str, str]:
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError(f"not a valid coordinate: {latitude}, {longitude}")
    return {"Latitude": f"{latitude:.7f}", "Longitude": f"{longitude:.7f}"}


def parse_response(
    resp: httpx.Response,
    *,
    source: Source,
    zip_code: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
) -> RateResult:
    """Turn a CDTFA response into a RateResult, or raise."""
    try:
        data: dict[str, Any] = resp.json(parse_float=Decimal)
    except ValueError as e:
        raise CdtfaError(f"CDTFA returned HTTP {resp.status_code} with a body that is not JSON") from e

    errors = data.get("errors") or []
    if resp.status_code == 400 or errors:
        messages = "; ".join(str(e.get("message", e)) for e in errors) or "bad request"
        raise InvalidAddressError(f"CDTFA rejected the request: {messages}")
    if resp.status_code != 200:
        raise CdtfaError(f"CDTFA returned HTTP {resp.status_code}")

    infos = data.get("taxRateInfo") or []
    if not infos:
        raise CdtfaError("CDTFA found no tax jurisdiction for this location")
    candidates = tuple(_jurisdiction(i) for i in infos)

    flags: set[Flag] = set()
    geo = data.get("geocodeInfo") or {}
    matched = geo.get("formattedAddress")
    if source is Source.API_ADDRESS:
        confidence = str(geo.get("confidence", "")).lower()
        codes = [str(c).lower() for c in geo.get("matchCodes") or []]
        if confidence != "high" or any(c != "good" for c in codes):
            flags.add(Flag.LOW_CONFIDENCE)
        given, found = zip5(zip_code), zip5(matched)
        if given and found and given != found:
            flags.add(Flag.ZIP_MISMATCH)

    return RateResult(
        candidates=candidates,
        source=source,
        flags=frozenset(flags),
        matched_address=matched,
        latitude=latitude,
        longitude=longitude,
    )


def _jurisdiction(info: dict[str, Any]) -> Jurisdiction:
    rate = info.get("rate")
    if not isinstance(rate, (Decimal, int)) or not 0 < rate < 1:
        raise CdtfaError(f"CDTFA returned an unexpected rate: {rate!r}")
    city = str(info.get("city") or "").strip()
    return Jurisdiction(
        rate=Decimal(rate),
        name=str(info.get("jurisdiction") or "").strip(),
        county=str(info.get("county") or "").strip(),
        city=None if city.upper() in ("", "UNINCORPORATED") else city,
        tax_area_code=str(info["tac"]) if info.get("tac") else None,
    )


class CdtfaClient:
    """Synchronous CDTFA client. Pass your own ``httpx.Client`` to control pooling and proxies."""

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        timeout: float = 10.0,
        retries: int = 2,
        backoff: float = 0.5,
        http: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.retries, self.backoff = retries, backoff
        self._owns = http is None
        self._http = http or httpx.Client(timeout=timeout, headers={"User-Agent": _http.USER_AGENT})

    def by_point(self, latitude: float, longitude: float) -> RateResult:
        resp = self._get("GetRateByLngLat", _point_params(latitude, longitude))
        return parse_response(resp, source=Source.API_POINT, latitude=latitude, longitude=longitude)

    def by_address(self, street: str, city: str | None = None, zip_code: str | None = None) -> RateResult:
        resp = self._get("GetRateByAddress", _address_params(street, city, zip_code))
        return parse_response(resp, source=Source.API_ADDRESS, zip_code=zip_code)

    def _get(self, path: str, params: dict[str, str]) -> httpx.Response:
        return _http.get(
            self._http,
            f"{self.base_url}/{path}",
            params,
            retries=self.retries,
            backoff=self.backoff,
            service="CDTFA",
        )

    def close(self) -> None:
        if self._owns:
            self._http.close()

    def __enter__(self) -> CdtfaClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class AsyncCdtfaClient:
    """Asynchronous CDTFA client."""

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        timeout: float = 10.0,
        retries: int = 2,
        backoff: float = 0.5,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.retries, self.backoff = retries, backoff
        self._owns = http is None
        self._http = http or httpx.AsyncClient(timeout=timeout, headers={"User-Agent": _http.USER_AGENT})

    async def by_point(self, latitude: float, longitude: float) -> RateResult:
        resp = await self._get("GetRateByLngLat", _point_params(latitude, longitude))
        return parse_response(resp, source=Source.API_POINT, latitude=latitude, longitude=longitude)

    async def by_address(
        self, street: str, city: str | None = None, zip_code: str | None = None
    ) -> RateResult:
        resp = await self._get("GetRateByAddress", _address_params(street, city, zip_code))
        return parse_response(resp, source=Source.API_ADDRESS, zip_code=zip_code)

    async def _get(self, path: str, params: dict[str, str]) -> httpx.Response:
        return await _http.aget(
            self._http,
            f"{self.base_url}/{path}",
            params,
            retries=self.retries,
            backoff=self.backoff,
            service="CDTFA",
        )

    async def aclose(self) -> None:
        if self._owns:
            await self._http.aclose()

    async def __aenter__(self) -> AsyncCdtfaClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()
