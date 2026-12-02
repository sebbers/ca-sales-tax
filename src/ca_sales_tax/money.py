"""Cent-safe sales tax arithmetic.

Every function takes amounts as ``Decimal``, ``int`` or numeric ``str`` and refuses ``float``,
because a binary float cannot hold most cent values exactly (``0.1 + 0.2 != 0.3``).
Results are ``Decimal`` values quantized to the cent.

Tax is rounded half-up to the cent: half a cent or more rounds up. That is how California
retailers compute the tax reimbursement they charge.

The rules these functions keep:

* Tax on an order is computed once, on the order's taxable total, then allocated across the
  lines. The line taxes always add up to the order tax.
* Refunds are prorated cumulatively, so a series of partial refunds that adds up to the whole
  sale returns exactly the tax that was collected: never a cent more, never a cent less.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import NamedTuple

Amount = Decimal | int | str
CENT = Decimal("0.01")


def to_decimal(value: Amount, name: str = "amount") -> Decimal:
    """Convert an amount to Decimal, refusing floats and non-finite values."""
    if isinstance(value, (bool, float)):
        raise TypeError(f"{name} must be Decimal, int or str, not {type(value).__name__}")
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, (int, str)):
        try:
            d = Decimal(value)
        except ArithmeticError as e:
            raise ValueError(f"{name} is not a number: {value!r}") from e
    else:
        raise TypeError(f"{name} must be Decimal, int or str, not {type(value).__name__}")
    if not d.is_finite():
        raise ValueError(f"{name} must be finite, got {value!r}")
    return d


def round_cents(value: Amount) -> Decimal:
    """Round half-up to the cent."""
    return to_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _rate(rate: Amount) -> Decimal:
    r = to_decimal(rate, "rate")
    if not Decimal(0) <= r < Decimal(1):
        raise ValueError(f"rate must be a fraction between 0 and 1 (e.g. 0.0875), got {rate!r}")
    return r


def _cents(value: Amount, name: str) -> Decimal:
    d = to_decimal(value, name)
    if d != d.quantize(CENT):
        raise ValueError(f"{name} has fractions of a cent: {value!r}")
    return d.quantize(CENT)


def tax(amount: Amount, rate: Amount) -> Decimal:
    """Tax on one taxable amount, rounded half-up to the cent.

    >>> tax("19.99", "0.0875")
    Decimal('1.75')
    """
    return round_cents(_cents(amount, "amount") * _rate(rate))


def allocate(total: Amount, weights: Sequence[Amount]) -> list[Decimal]:
    """Split ``total`` across ``weights`` in proportion, in whole cents, with nothing lost.

    Uses the largest-remainder method: each share is first rounded toward zero, then the
    cents left over go to the shares with the largest remainders (earliest first on ties).
    The result always sums to ``total`` exactly.

    >>> allocate("0.10", [1, 1, 1])
    [Decimal('0.04'), Decimal('0.03'), Decimal('0.03')]
    """
    t = _cents(total, "total")
    ws = [to_decimal(w, "weight") for w in weights]
    if not ws:
        raise ValueError("weights must not be empty")
    if any(w < 0 for w in ws):
        raise ValueError("weights must not be negative")
    weight_sum = sum(ws, Decimal(0))
    if weight_sum == 0:
        if t == 0:
            return [Decimal("0.00") for _ in ws]
        raise ValueError("cannot allocate a non-zero total over weights that sum to zero")

    sign = -1 if t < 0 else 1
    total_cents = int(abs(t) * 100)
    exact = [Decimal(total_cents) * w / weight_sum for w in ws]
    floors = [int(e) for e in exact]  # e >= 0, so int() is floor
    leftover = total_cents - sum(floors)
    by_remainder = sorted(range(len(ws)), key=lambda i: (-(exact[i] - floors[i]), i))
    for i in by_remainder[:leftover]:
        floors[i] += 1
    return [(Decimal(sign * c) / 100).quantize(CENT) for c in floors]


class OrderTax(NamedTuple):
    total: Decimal
    """Tax on the whole order."""
    lines: list[Decimal]
    """Each line's share of ``total``; these add up to ``total`` exactly."""


def order_tax(line_amounts: Sequence[Amount], rate: Amount, discount: Amount = 0) -> OrderTax:
    """Tax for an order: computed on the taxable total, then shared across the lines.

    ``discount`` is an order-level discount (a coupon), spread across the lines in proportion
    to their amounts before tax is computed, because California taxes the discounted price.

    Rounding each line separately and adding the results can be off by a cent or more
    from the tax on the total; this never is.

    >>> order_tax(["0.05", "0.05", "0.05"], "0.10")
    OrderTax(total=Decimal('0.02'), lines=[Decimal('0.01'), Decimal('0.01'), Decimal('0.00')])
    """
    amounts = [_cents(a, "line amount") for a in line_amounts]
    if any(a < 0 for a in amounts):
        raise ValueError("line amounts must not be negative")
    d = _cents(discount, "discount")
    subtotal = sum(amounts, Decimal(0))
    if not Decimal(0) <= d <= subtotal:
        raise ValueError(f"discount must be between 0 and the subtotal {subtotal}, got {d}")
    discounted = [a - s for a, s in zip(amounts, allocate(d, amounts), strict=True)] if d else amounts
    total = tax(subtotal - d, rate)
    return OrderTax(total, allocate(total, discounted))


class Split(NamedTuple):
    price: Decimal
    tax: Decimal


def split_inclusive(total: Amount, rate: Amount) -> Split:
    """Split a tax-included amount into price and tax that add back up to ``total``.

    The price is the amount whose tax, added to it, gives ``total``; when no exact price
    exists (some totals can't be reached by rounding), the price is rounded to the cent
    and the tax takes the remainder.

    >>> split_inclusive("10.88", "0.0875")
    Split(price=Decimal('10.00'), tax=Decimal('0.88'))
    """
    t = _cents(total, "total")
    r = _rate(rate)
    price = round_cents(t / (1 + r))
    # Prefer a price whose own tax reproduces the total, if a neighbor does and this doesn't.
    for candidate in (price, price - CENT, price + CENT):
        if candidate + tax(candidate, r) == t:
            price = candidate
            break
    return Split(price, t - price)


def refund_tax(
    *,
    sale_amount: Amount,
    sale_tax: Amount,
    refund_amount: Amount,
    previously_refunded: Amount = 0,
) -> Decimal:
    """Tax to return with a refund of part (or the rest) of a sale.

    The tax refunded so far is always the cumulative share of the amount refunded so far,
    rounded to the cent. A series of partial refunds that adds up to the whole sale therefore
    returns exactly ``sale_tax``, however the refunds were split.

    ``sale_tax`` is the tax that was actually collected, so a rate change between the sale and
    the refund does not matter.

    >>> refund_tax(sale_amount="10.00", sale_tax="0.88", refund_amount="3.33")
    Decimal('0.29')
    >>> refund_tax(sale_amount="10.00", sale_tax="0.88", refund_amount="6.67", previously_refunded="3.33")
    Decimal('0.59')
    """
    sale = _cents(sale_amount, "sale_amount")
    collected = _cents(sale_tax, "sale_tax")
    refund = _cents(refund_amount, "refund_amount")
    before = _cents(previously_refunded, "previously_refunded")
    if sale <= 0:
        raise ValueError("sale_amount must be positive")
    if collected < 0:
        raise ValueError("sale_tax must not be negative")
    if refund < 0 or before < 0:
        raise ValueError("refund amounts must not be negative")
    if before + refund > sale:
        raise ValueError(f"refunds would total {before + refund}, more than the sale amount {sale}")

    def share(refunded: Decimal) -> Decimal:
        return round_cents(collected * refunded / sale)

    return share(before + refund) - share(before)
