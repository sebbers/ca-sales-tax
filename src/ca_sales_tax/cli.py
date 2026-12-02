"""Command line: ``ca-sales-tax lookup|point|city|tax|refund``."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date

from . import __version__
from ._http import ServiceUnavailableError
from .cdtfa import CdtfaError, InvalidAddressError
from .lookup import AddressNotFoundError, NotInCaliforniaError, TaxRateLookup
from .models import RateResult
from .money import order_tax, refund_tax, split_inclusive
from .table import NotInTableError, RateTable


def _pct(rate: object) -> str:
    from decimal import Decimal

    assert isinstance(rate, Decimal)
    return f"{(rate * 100).normalize():f}%"


def _print_result(result: RateResult, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result.to_dict(), indent=2))
        return
    if result.matched_address:
        print(f"Matched:  {result.matched_address}")
    for c in result.candidates:
        tac = f"  (tax area {c.tax_area_code})" if c.tax_area_code else ""
        print(f"Rate:     {_pct(c.rate)}  {c.name}, {c.county} County{tac}")
    if result.ambiguous:
        print(f"Ambiguous: on a boundary between {len(result.candidates)} jurisdictions")
    print(f"Source:   {result.source.value}")
    for f in sorted(result.flags, key=lambda f: f.value):
        print(f"Flag:     {f.value}")
    print("Verified" if result.verified else "Not verified: check the flags above")


def _cmd_lookup(args: argparse.Namespace) -> int:
    with TaxRateLookup(fallback=args.fallback) as lookup:
        result = lookup.address(args.street, args.city, args.zip)
    _print_result(result, args.json)
    return 0 if result.verified else 3


def _cmd_point(args: argparse.Namespace) -> int:
    with TaxRateLookup() as lookup:
        result = lookup.point(args.latitude, args.longitude)
    _print_result(result, args.json)
    return 0


def _cmd_city(args: argparse.Namespace) -> int:
    table = RateTable.load(args.on)
    result = table.unincorporated(args.name) if args.unincorporated else table.city(args.name, args.county)
    if args.json:
        print(json.dumps({"effective": table.effective.isoformat(), **result.to_dict()}, indent=2))
    else:
        j = result.jurisdiction
        print(f"{_pct(j.rate)}  {j.name}, {j.county} County  (published table effective {table.effective})")
        print("Approximate: districts covering part of a city or county are not in the table")
    return 0


def _cmd_tax(args: argparse.Namespace) -> int:
    if args.inclusive:
        if len(args.amounts) != 1:
            raise ValueError("--inclusive takes exactly one amount")
        price, t = split_inclusive(args.amounts[0], args.rate)
        print(f"Price {price}  Tax {t}  Total {price + t}")
        return 0
    result = order_tax(args.amounts, args.rate, args.discount)
    for amount, line in zip(args.amounts, result.lines, strict=True):
        print(f"{amount:>12}  tax {line}")
    print(f"{'Tax':>12}  {result.total}")
    return 0


def _cmd_refund(args: argparse.Namespace) -> int:
    t = refund_tax(
        sale_amount=args.sale,
        sale_tax=args.sale_tax,
        refund_amount=args.amount,
        previously_refunded=args.previously_refunded,
    )
    print(f"Refund {args.amount} + tax {t}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ca-sales-tax", description="California sales tax rates and tax math.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("lookup", help="rate for a street address (exit code 3 if not verified)")
    s.add_argument("street")
    s.add_argument("--city")
    s.add_argument("--zip")
    s.add_argument("--fallback", action="store_true", help="use the published table if CDTFA is down")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=_cmd_lookup)

    s = sub.add_parser("point", help="rate at a latitude/longitude")
    s.add_argument("latitude", type=float)
    s.add_argument("longitude", type=float)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=_cmd_point)

    s = sub.add_parser("city", help="rate for a city or county from the published table (offline)")
    s.add_argument("name", help="city name, or county name with --unincorporated")
    s.add_argument("--county")
    s.add_argument("--unincorporated", action="store_true")
    s.add_argument("--on", type=date.fromisoformat, help="date (YYYY-MM-DD); default today")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=_cmd_city)

    s = sub.add_parser("tax", help="tax for one or more line amounts")
    s.add_argument("amounts", nargs="+")
    s.add_argument("--rate", required=True, help="e.g. 0.0875")
    s.add_argument("--discount", default="0", help="order-level discount, spread across lines")
    s.add_argument("--inclusive", action="store_true", help="split a tax-included total")
    s.set_defaults(func=_cmd_tax)

    s = sub.add_parser("refund", help="tax to return with a (partial) refund")
    s.add_argument("amount")
    s.add_argument("--sale", required=True, help="original pre-tax sale amount")
    s.add_argument("--sale-tax", required=True, help="tax collected on the sale")
    s.add_argument("--previously-refunded", default="0")
    s.set_defaults(func=_cmd_refund)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (InvalidAddressError, AddressNotFoundError, NotInCaliforniaError, NotInTableError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except (ServiceUnavailableError, CdtfaError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 4
    except (ValueError, TypeError, LookupError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
