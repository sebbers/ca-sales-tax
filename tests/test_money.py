from __future__ import annotations

import doctest
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ca_sales_tax import money
from ca_sales_tax.money import allocate, order_tax, refund_tax, round_cents, split_inclusive, tax

cents = st.integers(min_value=0, max_value=10_000_000).map(lambda c: Decimal(c) / 100)
positive_cents = st.integers(min_value=1, max_value=10_000_000).map(lambda c: Decimal(c) / 100)
# Real California rates run from 7.25% to about 11.25%; test a wider band.
rates = st.integers(min_value=0, max_value=200_000).map(lambda r: Decimal(r) / 1_000_000)


def test_doctests() -> None:
    assert doctest.testmod(money).failed == 0


def test_rounds_half_up() -> None:
    assert round_cents("0.005") == Decimal("0.01")
    assert round_cents("0.0049") == Decimal("0.00")
    assert round_cents("-0.005") == Decimal("-0.01")
    assert tax("10.00", "0.0875") == Decimal("0.88")  # 0.875 rounds up


@pytest.mark.parametrize("bad", [0.1, 1.0, True])
def test_refuses_floats_and_bools(bad: object) -> None:
    with pytest.raises(TypeError):
        tax(bad, "0.0875")  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "abc"])
def test_refuses_non_numbers(bad: str) -> None:
    with pytest.raises(ValueError):
        tax(bad, "0.0875")


def test_refuses_fractional_cents_and_bad_rates() -> None:
    with pytest.raises(ValueError, match="fractions of a cent"):
        tax("1.005", "0.0875")
    with pytest.raises(ValueError, match="fraction between 0 and 1"):
        tax("1.00", "8.75")  # a percentage passed where a fraction belongs


def test_order_tax_is_computed_on_the_total_not_per_line() -> None:
    # Per-line rounding would give 3 x 0.01 = 0.03; tax on the 0.15 total is 0.02.
    result = order_tax(["0.05", "0.05", "0.05"], "0.10")
    assert result.total == Decimal("0.02")
    assert sum(result.lines) == result.total


def test_order_discount_is_taxed_after_discount() -> None:
    result = order_tax(["60.00", "40.00"], "0.10", discount="10.00")
    assert result.total == Decimal("9.00")
    assert result.lines == [Decimal("5.40"), Decimal("3.60")]


def test_discount_bounds() -> None:
    with pytest.raises(ValueError):
        order_tax(["10.00"], "0.10", discount="10.01")


def test_allocate_edge_cases() -> None:
    assert allocate("0.00", [0, 0]) == [Decimal("0.00"), Decimal("0.00")]
    assert allocate("-0.10", [1, 1, 1]) == [Decimal("-0.04"), Decimal("-0.03"), Decimal("-0.03")]
    with pytest.raises(ValueError):
        allocate("0.01", [0, 0])
    with pytest.raises(ValueError):
        allocate("0.01", [])


@given(total=cents, weights=st.lists(cents, min_size=1, max_size=20))
def test_allocate_never_loses_a_cent(total: Decimal, weights: list[Decimal]) -> None:
    if sum(weights) == 0:
        return
    shares = allocate(total, weights)
    assert sum(shares) == total
    assert all(s >= 0 for s in shares)
    # Every share is within one cent of its exact proportional value.
    weight_sum = sum(weights)
    for s, w in zip(shares, weights, strict=True):
        assert abs(s - total * w / weight_sum) < Decimal("0.01")


@given(lines=st.lists(cents, min_size=1, max_size=20), rate=rates)
def test_order_line_taxes_sum_to_total(lines: list[Decimal], rate: Decimal) -> None:
    result = order_tax(lines, rate)
    assert sum(result.lines) == result.total == tax(sum(lines), rate)


@given(total=cents, rate=rates)
def test_inclusive_split_adds_back_up(total: Decimal, rate: Decimal) -> None:
    price, t = split_inclusive(total, rate)
    assert price + t == total
    assert abs(t - tax(price, rate)) <= Decimal("0.01")


@given(price=cents, rate=rates)
def test_inclusive_split_recovers_a_real_price(price: Decimal, rate: Decimal) -> None:
    # A total produced by price + tax(price) must split back into exactly that price and tax,
    # unless two prices round to the same total (then either is a valid answer).
    total = price + tax(price, rate)
    got = split_inclusive(total, rate)
    assert got.price + tax(got.price, rate) == total


@given(
    sale=positive_cents,
    rate=rates,
    cuts=st.lists(st.integers(min_value=1, max_value=1000), min_size=1, max_size=10),
)
def test_partial_refunds_return_exactly_the_tax_collected(
    sale: Decimal, rate: Decimal, cuts: list[int]
) -> None:
    collected = tax(sale, rate)
    pieces = allocate(sale, cuts)  # split the sale into partial refunds that add up to it
    refunded_tax = Decimal("0.00")
    so_far = Decimal("0.00")
    for piece in pieces:
        step = refund_tax(
            sale_amount=sale, sale_tax=collected, refund_amount=piece, previously_refunded=so_far
        )
        assert step >= 0
        refunded_tax += step
        so_far += piece
        assert refunded_tax <= collected
    assert refunded_tax == collected


def test_refund_cannot_exceed_sale() -> None:
    with pytest.raises(ValueError, match="more than the sale"):
        refund_tax(sale_amount="10.00", sale_tax="0.88", refund_amount="5.00", previously_refunded="5.01")


def test_refund_uses_tax_collected_not_current_rate() -> None:
    # Sold at 10.25%; the rate later rose to 11.25%. A full refund returns what was collected.
    assert refund_tax(sale_amount="100.00", sale_tax="10.25", refund_amount="100.00") == Decimal("10.25")
