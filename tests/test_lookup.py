from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import httpx
import pytest
import respx

from ca_sales_tax import (
    AddressNotFoundError,
    AsyncCdtfaClient,
    AsyncTaxRateLookup,
    CdtfaClient,
    Flag,
    GeocodeMatch,
    InvalidAddressError,
    NotInCaliforniaError,
    ServiceUnavailableError,
    Source,
    TaxRateLookup,
)
from ca_sales_tax.cdtfa import BASE_URL
from ca_sales_tax.lookup import is_po_box

from .conftest import AsyncFakeGeocoder, FakeGeocoder, fixture, point_response

ADDR = f"{BASE_URL}/GetRateByAddress"
POINT = f"{BASE_URL}/GetRateByLngLat"
UNINC_LA = ("0.1025", "UNINCORPORATED AREA-LOS ANGELES", None, "LOS ANGELES", "19998D290000")
SAC = ("0.0875", "SACRAMENTO", "SACRAMENTO", "SACRAMENTO", "340607050000")


def lookup(geocoder: FakeGeocoder, *, fallback: bool = False) -> TaxRateLookup:
    return TaxRateLookup(geocoder=geocoder, cdtfa=CdtfaClient(backoff=0), fallback=fallback)


@respx.mock
def test_verified_lookup(sacramento: GeocodeMatch) -> None:
    route = respx.get(POINT).respond(200, json=point_response(SAC))
    result = lookup(FakeGeocoder(sacramento)).address("1001 I St", "Sacramento", "95814")
    assert result.rate == Decimal("0.0875")
    assert result.source is Source.API_POINT
    assert result.flags == frozenset()
    assert result.verified
    assert result.matched_address == sacramento.matched_address
    # CDTFA is asked about the geocoded point, not the raw address.
    assert route.calls.last.request.url.params["Latitude"].startswith("38.5814")


@respx.mock
def test_mailing_city_is_not_the_tax_jurisdiction(east_la: GeocodeMatch) -> None:
    respx.get(POINT).respond(200, json=point_response(UNINC_LA))
    result = lookup(FakeGeocoder(east_la)).address("4801 E 3rd St", "Los Angeles", "90022")
    assert result.jurisdiction.unincorporated
    assert result.flags == {Flag.POSTAL_CITY_DIFFERS}
    assert result.verified  # informational: geocoder and CDTFA agree it's unincorporated


@respx.mock
def test_disagreement_between_geocoder_and_cdtfa(east_la: GeocodeMatch) -> None:
    # The geocoder says "inside the city of Los Angeles"; CDTFA says unincorporated.
    respx.get(POINT).respond(200, json=point_response(UNINC_LA))
    in_city = replace(east_la, place="Los Angeles")
    result = lookup(FakeGeocoder(in_city)).address("4801 E 3rd St", "Los Angeles", "90022")
    assert Flag.JURISDICTION_DISAGREEMENT in result.flags
    assert not result.verified


@respx.mock
def test_county_disagreement(sacramento: GeocodeMatch) -> None:
    respx.get(POINT).respond(200, json=point_response(SAC))
    result = lookup(FakeGeocoder(replace(sacramento, county="Yolo"))).address(
        "1001 I St", "Sacramento", "95814"
    )
    assert Flag.JURISDICTION_DISAGREEMENT in result.flags


@respx.mock
def test_geocoder_without_places_skips_cross_check(sacramento: GeocodeMatch) -> None:
    respx.get(POINT).respond(200, json=point_response(SAC))
    bare = replace(sacramento, county=None, place=None)
    assert lookup(FakeGeocoder(bare)).address("1001 I St", "Sacramento", "95814").verified


@respx.mock
def test_zip_mismatch_from_geocoder(sacramento: GeocodeMatch) -> None:
    respx.get(POINT).respond(200, json=point_response(SAC))
    result = lookup(FakeGeocoder(sacramento)).address("1001 I St", "Sacramento", "95816")
    assert Flag.ZIP_MISMATCH in result.flags
    assert not result.verified


@respx.mock
def test_zip_plus_four_is_compared_on_five_digits(sacramento: GeocodeMatch) -> None:
    respx.get(POINT).respond(200, json=point_response(SAC))
    assert lookup(FakeGeocoder(sacramento)).address("1001 I St", "Sacramento", "95814-1234").verified


@respx.mock
def test_several_geocoder_matches_lower_confidence(sacramento: GeocodeMatch) -> None:
    respx.get(POINT).respond(200, json=point_response(SAC))
    many = replace(sacramento, extra={"match_count": 2})
    assert Flag.LOW_CONFIDENCE in lookup(FakeGeocoder(many)).address("1001 I St", "Sacramento", "95814").flags


def test_not_in_california(sacramento: GeocodeMatch) -> None:
    reno = replace(sacramento, state="NV", matched_address="1 E 1ST ST, RENO, NV, 89501")
    with pytest.raises(NotInCaliforniaError, match="NV"):
        lookup(FakeGeocoder(reno)).address("1 E 1st St", "Reno", "89501")


@pytest.mark.parametrize("street", ["PO Box 123", "P.O. Box 9", "p o box 4", "Post Office Box 1", "POB 12"])
def test_po_boxes_are_refused_before_any_request(street: str) -> None:
    geo = FakeGeocoder()
    with pytest.raises(InvalidAddressError, match="PO boxes"):
        lookup(geo).address(street, "Sacramento", "95812")
    assert geo.calls == []


@pytest.mark.parametrize("street", ["123 Pobox Ln", "1 Post Office Rd", "500 Boxwood Dr"])
def test_not_po_boxes(street: str) -> None:
    assert not is_po_box(street)


def test_blank_street() -> None:
    with pytest.raises(InvalidAddressError):
        lookup(FakeGeocoder()).address("  ", "Sacramento", "95814")


@respx.mock
def test_unmatched_address_refuses_cdtfa_guess_with_wrong_zip() -> None:
    respx.get(ADDR).respond(200, json=fixture("fake.json"))
    with pytest.raises(AddressNotFoundError) as e:
        lookup(FakeGeocoder(None)).address("1 Nowhere Rd", "Fakeville", "99999")
    assert e.value.cdtfa_guess is not None
    assert "Bakersfield" in (e.value.cdtfa_guess.matched_address or "")


@respx.mock
def test_unmatched_address_without_zip_is_refused() -> None:
    respx.get(ADDR).respond(200, json=fixture("sacramento.json"))
    with pytest.raises(AddressNotFoundError, match="ZIP"):
        lookup(FakeGeocoder(None)).address("1001 I St", "Sacramento")


@respx.mock
def test_unmatched_address_accepts_a_consistent_cdtfa_match() -> None:
    # e.g. a new subdivision missing from Census street data.
    respx.get(ADDR).respond(200, json=fixture("sacramento.json"))
    result = lookup(FakeGeocoder(None)).address("1001 I St", "Sacramento", "95814")
    assert result.source is Source.API_ADDRESS
    assert result.rate == Decimal("0.0875")


@respx.mock
def test_geocoder_outage_uses_guarded_cdtfa_match() -> None:
    respx.get(ADDR).respond(200, json=fixture("sacramento.json"))
    geo = FakeGeocoder(error=ServiceUnavailableError("census down"))
    assert lookup(geo).address("1001 I St", "Sacramento", "95814").source is Source.API_ADDRESS


@respx.mock
def test_cdtfa_outage_raises_without_fallback(east_la: GeocodeMatch) -> None:
    respx.get(POINT).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(ServiceUnavailableError):
        lookup(FakeGeocoder(east_la)).address("4801 E 3rd St", "Los Angeles", "90022")


@respx.mock
def test_cdtfa_outage_falls_back_to_table(east_la: GeocodeMatch, sacramento: GeocodeMatch) -> None:
    respx.get(POINT).respond(503)
    uninc = lookup(FakeGeocoder(east_la), fallback=True).address("4801 E 3rd St", "Los Angeles", "90022")
    assert uninc.source is Source.TABLE
    assert uninc.jurisdiction.unincorporated and uninc.rate == Decimal("0.1025")
    assert Flag.APPROXIMATE in uninc.flags and not uninc.verified
    city = lookup(FakeGeocoder(sacramento), fallback=True).address("1001 I St", "Sacramento", "95814")
    assert city.rate == Decimal("0.0875")


@respx.mock
async def test_async_lookup(east_la: GeocodeMatch) -> None:
    respx.get(POINT).respond(200, json=point_response(UNINC_LA))
    async with AsyncTaxRateLookup(
        geocoder=AsyncFakeGeocoder(east_la), cdtfa=AsyncCdtfaClient(backoff=0)
    ) as lk:
        result = await lk.address("4801 E 3rd St", "Los Angeles", "90022")
    assert result.rate == Decimal("0.1025") and result.verified
