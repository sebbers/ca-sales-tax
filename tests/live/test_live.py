"""Tricky addresses checked against the real Census and CDTFA services.

Run with ``uv run pytest -m live``. Rates change, so these assert the jurisdiction and the
flags, not the rate. CI runs them on a weekly schedule to catch changes in either service.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import ca_sales_tax
from ca_sales_tax import TaxRateLookup

CASES: list[dict[str, Any]] = json.loads((Path(__file__).parent / "cases.json").read_text())

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def lookup() -> Iterator[TaxRateLookup]:
    with TaxRateLookup() as lk:
        yield lk


@pytest.mark.parametrize("case", CASES, ids=[c["why"][:50] for c in CASES])
def test_case(lookup: TaxRateLookup, case: dict[str, Any]) -> None:
    expect = case["expect"]
    if "error" in expect:
        with pytest.raises(getattr(ca_sales_tax, expect["error"])):
            lookup.address(case["street"], case["city"], case["zip"])
        return
    result = lookup.address(case["street"], case["city"], case["zip"])
    j = result.jurisdiction
    assert (j.name, j.county) == (expect["jurisdiction"], expect["county"])
    assert sorted(f.value for f in result.flags) == expect["flags"]
    assert result.verified
    assert 0.07 <= float(j.rate) <= 0.13
