from __future__ import annotations

from decimal import Decimal

import httpx
import pytest
import respx

from ca_sales_tax import (
    AmbiguousRateError,
    AsyncCdtfaClient,
    CdtfaClient,
    CdtfaError,
    Flag,
    InvalidAddressError,
    ServiceUnavailableError,
    Source,
)
from ca_sales_tax.cdtfa import BASE_URL

from .conftest import fixture, point_response

ADDR = f"{BASE_URL}/GetRateByAddress"
POINT = f"{BASE_URL}/GetRateByLngLat"


def client() -> CdtfaClient:
    return CdtfaClient(backoff=0)


@respx.mock
def test_by_address_parses_a_good_match() -> None:
    respx.get(ADDR).respond(200, json=fixture("sacramento.json"))
    result = client().by_address("1001 I St", "Sacramento", "95814")
    assert result.rate == Decimal("0.0875")
    assert result.source is Source.API_ADDRESS
    j = result.jurisdiction
    assert (j.name, j.city, j.county, j.tax_area_code) == (
        "SACRAMENTO",
        "SACRAMENTO",
        "SACRAMENTO",
        "340607050000",
    )
    assert result.flags == frozenset()
    assert result.verified


@respx.mock
def test_rate_is_exact_decimal_not_float() -> None:
    respx.get(ADDR).respond(200, json=fixture("sacramento.json"))
    rate = client().by_address("1001 I St", "Sacramento", "95814").rate
    assert isinstance(rate, Decimal) and str(rate) == "0.0875"


@respx.mock
def test_unincorporated_has_no_city() -> None:
    respx.get(ADDR).respond(200, json=fixture("east_la.json"))
    j = client().by_address("4801 E 3rd St", "Los Angeles", "90022").jurisdiction
    assert j.unincorporated and j.city is None
    assert j.rate == Decimal("0.1025")


@respx.mock
def test_made_up_address_is_flagged_by_zip() -> None:
    # Recorded: CDTFA matched "1 Nowhere Rd, Fakeville 99999" to Bakersfield 93311,
    # with "High" confidence.
    respx.get(ADDR).respond(200, json=fixture("fake.json"))
    result = client().by_address("1 Nowhere Rd", "Fakeville", "99999")
    assert Flag.ZIP_MISMATCH in result.flags
    assert not result.verified


@respx.mock
def test_po_box_is_rejected_by_cdtfa() -> None:
    respx.get(ADDR).respond(400, json=fixture("po_box.json"))
    with pytest.raises(InvalidAddressError, match="PO Box"):
        client().by_address("PO Box 123", "Sacramento", "95812")


@respx.mock
def test_low_confidence_flag() -> None:
    body = fixture("sacramento.json")
    body["geocodeInfo"]["confidence"] = "Medium"
    respx.get(ADDR).respond(200, json=body)
    assert Flag.LOW_CONFIDENCE in client().by_address("1001 I St", "Sacramento", "95814").flags


@respx.mock
def test_boundary_point_is_ambiguous() -> None:
    respx.get(POINT).respond(
        200,
        json=point_response(
            ("0.1025", "LOS ANGELES", "LOS ANGELES", "LOS ANGELES", "19050D290000"),
            ("0.11", "WEST HOLLYWOOD", "WEST HOLLYWOOD", "LOS ANGELES", "19054D990000"),
        ),
    )
    result = client().by_point(34.09, -118.36)
    assert result.ambiguous
    assert result.max_rate == Decimal("0.11")
    with pytest.raises(AmbiguousRateError) as e:
        _ = result.rate
    assert len(e.value.candidates) == 2
    assert result.to_dict()["rate"] is None


@respx.mock
def test_point_sends_coordinates() -> None:
    route = respx.get(POINT).respond(
        200, json=point_response(("0.0875", "SACRAMENTO", "SACRAMENTO", "SACRAMENTO", "x"))
    )
    client().by_point(38.5814357, -121.4928990)
    params = route.calls.last.request.url.params
    assert params["Latitude"] == "38.5814357" and params["Longitude"] == "-121.4928990"


def test_point_rejects_swapped_coordinates() -> None:
    with pytest.raises(ValueError):
        client().by_point(-121.49, 38.58)


@respx.mock
def test_retries_server_errors_then_succeeds() -> None:
    route = respx.get(ADDR).mock(
        side_effect=[
            httpx.Response(503),
            httpx.ConnectError("boom"),
            httpx.Response(200, json=fixture("sacramento.json")),
        ]
    )
    assert client().by_address("1001 I St", "Sacramento", "95814").rate == Decimal("0.0875")
    assert route.call_count == 3


@respx.mock
def test_gives_up_after_retries() -> None:
    route = respx.get(ADDR).respond(503)
    with pytest.raises(ServiceUnavailableError, match="3 attempts"):
        client().by_address("1001 I St", "Sacramento", "95814")
    assert route.call_count == 3


@respx.mock
def test_does_not_retry_client_errors() -> None:
    route = respx.get(ADDR).respond(404, json={})
    with pytest.raises(CdtfaError):
        client().by_address("1001 I St", "Sacramento", "95814")
    assert route.call_count == 1


@respx.mock
@pytest.mark.parametrize(
    "body",
    [
        {"taxRateInfo": []},
        {"taxRateInfo": [{"rate": 8.75, "jurisdiction": "X", "city": "X", "county": "X"}]},
    ],
)
def test_unusable_bodies(body: dict[str, object]) -> None:
    respx.get(POINT).respond(200, json=body)
    with pytest.raises(CdtfaError):
        client().by_point(38.58, -121.49)


@respx.mock
def test_non_json_body() -> None:
    respx.get(POINT).respond(200, text="<html>maintenance</html>")
    with pytest.raises(CdtfaError, match="not JSON"):
        client().by_point(38.58, -121.49)


@respx.mock
async def test_async_client() -> None:
    respx.get(ADDR).respond(200, json=fixture("east_la.json"))
    async with AsyncCdtfaClient(backoff=0) as c:
        result = await c.by_address("4801 E 3rd St", "Los Angeles", "90022")
    assert result.rate == Decimal("0.1025")
