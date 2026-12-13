from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
import respx

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from ca_sales_tax import CdtfaClient, TaxRateLookup
from ca_sales_tax.cdtfa import BASE_URL
from demo import app as demo

from .conftest import EAST_LA, FakeGeocoder, fixture, point_response

POINT = f"{BASE_URL}/GetRateByLngLat"
ADDR = f"{BASE_URL}/GetRateByAddress"


def feature(city: str, cdtfa_id: str, ring_offset: float = 0.0) -> dict[str, Any]:
    o = ring_offset
    return {
        "type": "Feature",
        "properties": {"CITY": city, "COUNTY": "Los Angeles County", "CDTFA_ID": cdtfa_id},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[-118.2 + o, 34.0], [-118.1 + o, 34.0], [-118.1 + o, 34.1], [-118.2 + o, 34.0]]],
        },
    }


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(
        demo, "lookup", TaxRateLookup(geocoder=FakeGeocoder(EAST_LA), cdtfa=CdtfaClient(backoff=0))
    )
    demo._boundary.cache_clear()
    demo._city_pieces.cache_clear()
    demo._hits.clear()
    with TestClient(demo.app) as c:
        yield c


@respx.mock
def test_lookup(client: TestClient) -> None:
    respx.get(POINT).respond(
        200,
        json=point_response(
            ("0.1025", "UNINCORPORATED AREA-LOS ANGELES", None, "LOS ANGELES", "19998D290000")
        ),
    )
    r = client.get("/api/lookup", params={"street": "4801 E 3rd St", "city": "Los Angeles", "zip": "90022"})
    assert r.status_code == 200
    body = r.json()
    assert body["rate"] == "0.1025" and body["verified"] is True
    assert body["flags"] == ["postal_city_differs"]


@respx.mock
def test_lookup_not_found_includes_untrusted_guess(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        demo, "lookup", TaxRateLookup(geocoder=FakeGeocoder(None), cdtfa=CdtfaClient(backoff=0))
    )
    respx.get(ADDR).respond(200, json=fixture("fake.json"))
    r = client.get("/api/lookup", params={"street": "1 Nowhere Rd", "city": "Fakeville", "zip": "99999"})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["error"] == "address_not_found"
    assert "Bakersfield" in detail["cdtfa_guess"]["matched_address"]


def test_lookup_po_box(client: TestClient) -> None:
    r = client.get("/api/lookup", params={"street": "PO Box 5", "zip": "95812"})
    assert r.status_code == 422 and r.json()["detail"]["error"] == "invalid_address"


def test_lookup_requires_street(client: TestClient) -> None:
    assert client.get("/api/lookup").status_code == 422


def test_point_outside_california(client: TestClient) -> None:
    r = client.get("/api/point", params={"lat": 40.7, "lng": -74.0})
    assert r.status_code == 422 and r.json()["detail"]["error"] == "not_in_california"


@respx.mock
def test_point(client: TestClient) -> None:
    respx.get(POINT).respond(
        200, json=point_response(("0.11", "MONTEBELLO", "MONTEBELLO", "LOS ANGELES", "19025D760000"))
    )
    r = client.get("/api/point", params={"lat": 33.99, "lng": -118.12})
    assert r.status_code == 200 and r.json()["rate"] == "0.11"


@respx.mock
def test_boundary_draws_whole_city(client: TestClient) -> None:
    respx.get(demo.BOUNDARY_URL, params__contains={"geometryType": "esriGeometryPoint"}).respond(
        200, json={"features": [feature("Los Angeles", "19050")]}
    )
    respx.get(demo.BOUNDARY_URL, params__contains={"where": "CDTFA_ID='19050'"}).respond(
        200, json={"features": [feature("Los Angeles", "19050", o) for o in (0, 1, 2)]}
    )
    r = client.get("/api/boundary", params={"lat": 34.05, "lng": -118.24})
    body = r.json()
    assert r.status_code == 200
    assert (body["cdtfa_id"], body["city"]) == ("19050", "Los Angeles")
    assert len(body["geometry"]["features"]) == 3


@respx.mock
def test_boundary_unincorporated_draws_one_piece(client: TestClient) -> None:
    route = respx.get(demo.BOUNDARY_URL).respond(200, json={"features": [feature("Unincorporated", "19998")]})
    body = client.get("/api/boundary", params={"lat": 34.03, "lng": -118.16}).json()
    assert body["city"] is None and len(body["geometry"]["features"]) == 1
    assert route.call_count == 1  # no request for all 100+ pieces


@respx.mock
def test_boundary_none(client: TestClient) -> None:
    respx.get(demo.BOUNDARY_URL).respond(200, json={"features": []})
    assert client.get("/api/boundary", params={"lat": 34.0, "lng": -120.0}).status_code == 404


@respx.mock
def test_boundary_outage(client: TestClient) -> None:
    respx.get(demo.BOUNDARY_URL).respond(500)
    assert client.get("/api/boundary", params={"lat": 34.0, "lng": -118.0}).status_code == 503


def test_calc(client: TestClient) -> None:
    r = client.get("/api/calc", params={"rate": "0.1025", "amount": "100.00", "refund": "33.33"})
    assert r.json() == {"tax": "10.25", "total": "110.25", "refund_tax": "3.42"}


def test_calc_rejects_bad_amount(client: TestClient) -> None:
    r = client.get("/api/calc", params={"rate": "0.1025", "amount": "1.005"})
    assert r.status_code == 422 and r.json()["detail"]["error"] == "invalid_amount"


def test_rate_limit(client: TestClient) -> None:
    for _ in range(demo.RATE_LIMIT):
        assert client.get("/api/calc", params={"rate": "0.1", "amount": "1.00"}).status_code == 200
    assert client.get("/api/calc", params={"rate": "0.1", "amount": "1.00"}).status_code == 429


def test_page_and_assets(client: TestClient) -> None:
    assert "ca-sales-tax" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/vendor/leaflet/leaflet.js").status_code == 200
    assert client.get("/healthz").json()["status"] == "ok"


def test_heatmap_file_is_served_compressed(client: TestClient) -> None:
    r = client.get("/static/heatmap.geojson", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers["content-encoding"] == "gzip"
    body = r.json()  # the test client decompresses
    assert body["type"] == "FeatureCollection" and body["metadata"]["rates_as_of"]
    # Small API responses aren't worth compressing.
    assert "content-encoding" not in client.get("/healthz", headers={"Accept-Encoding": "gzip"}).headers


def test_pages_and_scripts_revalidate_but_vendor_caches(client: TestClient) -> None:
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert "cache-control" not in client.get("/static/vendor/leaflet/leaflet.js").headers
