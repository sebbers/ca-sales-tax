"""Address in, verified rate out.

``TaxRateLookup.address()`` runs these steps:

1. Refuse PO boxes. Sales tax follows where goods are delivered, and a PO box has no location.
2. Geocode the address with an independent geocoder (Census by default). No match is an
   error, not a guess.
3. Refuse addresses outside California, and flag a matched ZIP code that differs from the one given.
4. Ask CDTFA for the rate at the geocoded point.
5. Cross-check CDTFA's jurisdiction against the geocoder's county and city, and flag any
   disagreement. Also flag when the mailing city is not the taxing jurisdiction.

If the geocoder finds nothing (or is down), the lookup tries CDTFA's own address match, and accepts it
only if that match is high-confidence and its ZIP code equals the one given.

If CDTFA can't be reached and ``fallback=True``, the rate comes from the bundled table
using the geocoder's county and city, flagged ``APPROXIMATE``.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date

from ._http import ServiceUnavailableError
from .cdtfa import AsyncCdtfaClient, CdtfaClient, InvalidAddressError, zip5
from .geocode import AsyncCensusGeocoder, AsyncGeocoder, CensusGeocoder, Geocoder
from .models import Flag, GeocodeMatch, RateResult
from .table import NotInTableError, RateTable, normalize

# A box keyword followed by a box number: "PO Box 12", "P.O. Box #12", "POB 12", "Post Office Box 12".
_PO_BOX = re.compile(
    r"\b(?:p\.?\s*o\.?\s*box|post\s+office\s+box|p\.?\s*o\.?\s*b\.?)\s*(?:no\.?\s*)?#?\s*\d",
    re.IGNORECASE,
)


class AddressNotFoundError(LookupError):
    """No geocoder could place the address with confidence."""

    def __init__(self, message: str, cdtfa_guess: RateResult | None = None) -> None:
        super().__init__(message)
        self.cdtfa_guess = cdtfa_guess
        """CDTFA's own match, if it made one we refused to trust. Inspect it; don't charge from it."""


class NotInCaliforniaError(LookupError):
    """The address is outside California, so California's district rates don't apply."""


def is_po_box(street: str) -> bool:
    return bool(_PO_BOX.search(street))


def _check_input(street: str) -> None:
    if not street or not street.strip():
        raise InvalidAddressError("street address is required")
    if is_po_box(street):
        raise InvalidAddressError(
            "PO boxes have no location; use the street address where the goods are delivered"
        )


def _check_match(match: GeocodeMatch, zip_code: str | None) -> set[Flag]:
    if match.state.upper() != "CA":
        raise NotInCaliforniaError(f"{match.matched_address} is in {match.state or 'an unknown state'}")
    flags: set[Flag] = set()
    given, found = zip5(zip_code), zip5(match.zip_code)
    if given and found and given != found:
        flags.add(Flag.ZIP_MISMATCH)
    if int(str(match.extra.get("match_count", 1))) > 1:
        flags.add(Flag.LOW_CONFIDENCE)
    return flags


def _county_key(name: str) -> str:
    return normalize(name).removesuffix(" county")


def _same_county(a: str | None, b: str | None) -> bool:
    return a is not None and b is not None and _county_key(a) == _county_key(b)


def _reconcile(result: RateResult, match: GeocodeMatch, city: str | None, flags: set[Flag]) -> RateResult:
    """Cross-check CDTFA's answer against the geocoder's places and merge everything into one result."""
    flags = set(flags) | set(result.flags)
    if match.county is not None:

        def agrees(c_city: str | None, c_county: str) -> bool:
            if not _same_county(c_county, match.county):
                return False
            if c_city is None or match.place is None:
                return c_city is None and match.place is None
            return normalize(c_city) == normalize(match.place)

        if not any(agrees(c.city, c.county) for c in result.candidates):
            flags.add(Flag.JURISDICTION_DISAGREEMENT)

    mailing = city or match.postal_city
    if mailing and not result.ambiguous:
        j = result.candidates[0]
        if j.city is None or normalize(j.city) != normalize(mailing):
            flags.add(Flag.POSTAL_CITY_DIFFERS)

    return replace(
        result,
        flags=frozenset(flags),
        matched_address=match.matched_address,
        latitude=match.latitude,
        longitude=match.longitude,
    )


def _from_table(match: GeocodeMatch, flags: set[Flag], on: date | None) -> RateResult:
    if match.county is None:
        raise ServiceUnavailableError("CDTFA is unavailable and the geocoder gave no county to fall back on")
    try:
        result = RateTable.load(on).place(match.county, match.place)
    except NotInTableError as e:
        raise ServiceUnavailableError(f"CDTFA is unavailable and the table has no match: {e}") from e
    return replace(
        result,
        flags=result.flags | frozenset(flags),
        matched_address=match.matched_address,
        latitude=match.latitude,
        longitude=match.longitude,
    )


def _accept_cdtfa_guess(guess: RateResult, zip_code: str | None) -> RateResult:
    if not zip5(zip_code):
        raise AddressNotFoundError(
            "the geocoder found no match; give a ZIP code to allow checking CDTFA's own match", guess
        )
    if guess.flags & {Flag.ZIP_MISMATCH, Flag.LOW_CONFIDENCE}:
        raise AddressNotFoundError(
            f"the geocoder found no match, and CDTFA's match ({guess.matched_address}) can't be trusted",
            guess,
        )
    return guess


class TaxRateLookup:
    """Synchronous lookup. Reuse one instance; it holds HTTP connection pools."""

    def __init__(
        self,
        *,
        geocoder: Geocoder | None = None,
        cdtfa: CdtfaClient | None = None,
        fallback: bool = False,
        table_date: date | None = None,
    ) -> None:
        self._own_geo, self._own_cdtfa = geocoder is None, cdtfa is None
        self.geocoder: Geocoder = geocoder or CensusGeocoder()
        self.cdtfa = cdtfa or CdtfaClient()
        self.fallback = fallback
        self.table_date = table_date

    def address(self, street: str, city: str | None = None, zip_code: str | None = None) -> RateResult:
        _check_input(street)
        try:
            match = self.geocoder.geocode(street, city, zip_code)
        except ServiceUnavailableError:
            match = None  # take CDTFA's match, under the same ZIP and confidence guard
        if match is None:
            return _accept_cdtfa_guess(self.cdtfa.by_address(street, city, zip_code), zip_code)
        flags = _check_match(match, zip_code)
        try:
            result = self.cdtfa.by_point(match.latitude, match.longitude)
        except ServiceUnavailableError:
            if not self.fallback:
                raise
            return _from_table(match, flags, self.table_date)
        return _reconcile(result, match, city, flags)

    def point(self, latitude: float, longitude: float) -> RateResult:
        return self.cdtfa.by_point(latitude, longitude)

    def close(self) -> None:
        if self._own_cdtfa:
            self.cdtfa.close()
        if self._own_geo and isinstance(self.geocoder, CensusGeocoder):
            self.geocoder.close()

    def __enter__(self) -> TaxRateLookup:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class AsyncTaxRateLookup:
    """Asynchronous lookup."""

    def __init__(
        self,
        *,
        geocoder: AsyncGeocoder | None = None,
        cdtfa: AsyncCdtfaClient | None = None,
        fallback: bool = False,
        table_date: date | None = None,
    ) -> None:
        self._own_geo, self._own_cdtfa = geocoder is None, cdtfa is None
        self.geocoder: AsyncGeocoder = geocoder or AsyncCensusGeocoder()
        self.cdtfa = cdtfa or AsyncCdtfaClient()
        self.fallback = fallback
        self.table_date = table_date

    async def address(self, street: str, city: str | None = None, zip_code: str | None = None) -> RateResult:
        _check_input(street)
        try:
            match = await self.geocoder.geocode(street, city, zip_code)
        except ServiceUnavailableError:
            match = None  # take CDTFA's match, under the same ZIP and confidence guard
        if match is None:
            return _accept_cdtfa_guess(await self.cdtfa.by_address(street, city, zip_code), zip_code)
        flags = _check_match(match, zip_code)
        try:
            result = await self.cdtfa.by_point(match.latitude, match.longitude)
        except ServiceUnavailableError:
            if not self.fallback:
                raise
            return _from_table(match, flags, self.table_date)
        return _reconcile(result, match, city, flags)

    async def point(self, latitude: float, longitude: float) -> RateResult:
        return await self.cdtfa.by_point(latitude, longitude)

    async def aclose(self) -> None:
        if self._own_cdtfa:
            await self.cdtfa.aclose()
        if self._own_geo and isinstance(self.geocoder, AsyncCensusGeocoder):
            await self.geocoder.aclose()

    async def __aenter__(self) -> AsyncTaxRateLookup:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()
