from __future__ import annotations

import httpx
import pytest
import respx

from ca_sales_tax import CensusGeocoder, Geocoder, ServiceUnavailableError
from ca_sales_tax.geocode import CENSUS_URL

from .conftest import fixture


def geocoder() -> CensusGeocoder:
    return CensusGeocoder(backoff=0)


def test_census_geocoder_satisfies_protocol() -> None:
    assert isinstance(geocoder(), Geocoder)


@respx.mock
def test_city_address() -> None:
    respx.get(CENSUS_URL).respond(200, json=fixture("census_sacramento.json"))
    m = geocoder().geocode("1001 I St", "Sacramento", "95814")
    assert m is not None
    assert (m.state, m.zip_code, m.county, m.place) == ("CA", "95814", "Sacramento", "Sacramento")
    assert round(m.latitude, 3) == 38.581 and round(m.longitude, 3) == -121.493


@respx.mock
def test_unincorporated_address_has_no_place() -> None:
    # Recorded: a "Los Angeles" mailing address in unincorporated East Los Angeles.
    respx.get(CENSUS_URL).respond(200, json=fixture("census_east_la.json"))
    m = geocoder().geocode("4801 E 3rd St", "Los Angeles", "90022")
    assert m is not None
    assert m.county == "Los Angeles" and m.place is None
    assert m.postal_city == "LOS ANGELES"


@respx.mock
def test_no_match() -> None:
    respx.get(CENSUS_URL).respond(200, json=fixture("census_fake.json"))
    assert geocoder().geocode("1 Nowhere Rd", "Fakeville", "99999") is None


@respx.mock
def test_sends_structured_address() -> None:
    route = respx.get(CENSUS_URL).respond(200, json=fixture("census_fake.json"))
    geocoder().geocode("1 Main St", "Fresno", "93721")
    p = route.calls.last.request.url.params
    assert (p["street"], p["city"], p["zip"], p["state"]) == ("1 Main St", "Fresno", "93721", "CA")
    assert "Incorporated Places" in p["layers"]


@respx.mock
def test_bad_request_is_no_match() -> None:
    respx.get(CENSUS_URL).respond(400, json={"errors": ["Street is required"]})
    assert geocoder().geocode("", None, None) is None


@respx.mock
def test_outage() -> None:
    respx.get(CENSUS_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ServiceUnavailableError):
        geocoder().geocode("1001 I St", "Sacramento", "95814")
