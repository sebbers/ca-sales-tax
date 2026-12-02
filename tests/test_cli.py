from __future__ import annotations

import json

import pytest

from ca_sales_tax.cli import main


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_city(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "city", "Bell", "--on", "2027-01-01")
    assert code == 0 and "11.25%" in out and "2027-01-01" in out


def test_city_json(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "city", "Kern", "--unincorporated", "--on", "2026-10-01", "--json")
    data = json.loads(out)
    assert code == 0 and data["rate"] == "0.0825" and data["flags"] == ["approximate"]


def test_unknown_city(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "city", "Marina del Rey")
    assert code == 2 and "not an incorporated city" in err


def test_tax(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "tax", "0.05", "0.05", "0.05", "--rate", "0.10")
    assert code == 0 and out.rstrip().endswith("0.02")


def test_tax_inclusive(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "tax", "10.88", "--rate", "0.0875", "--inclusive")
    assert code == 0 and "Price 10.00  Tax 0.88" in out


def test_refund(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "refund", "3.33", "--sale", "10.00", "--sale-tax", "0.88")
    assert code == 0 and "tax 0.29" in out


def test_bad_input_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "tax", "1.005", "--rate", "0.0875")
    assert code == 2 and "fractions of a cent" in err
