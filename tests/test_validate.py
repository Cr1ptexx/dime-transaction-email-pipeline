"""Spec for docs/tasks/04-validate.md. Synthetic data only (no values from real statements)."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import pytest

from dime_transaction_email_pipeline.parse import ParsedConfirmation, ParsedSummary, ParsedTrade
from dime_transaction_email_pipeline.validate import (
    ValidationError,
    ValidationFailure,
    half_step,
    validate_confirmation,
)

# ------------------------------------------------------------------ fixtures
# Every row below is internally consistent at FX 33.0000:
#   BUY: 1.5000000 x 100.00 = 150.00 · 150.00 + 0.16 - 0.00 = 150.16 · x33 -> 4,950.00 / 5.28 / 4,955.28
#   SEL: 0.0012345 x 12,345.67 = 15.2407 · 15.24 - 0.02 - 0.00 = 15.22 · x33 -> 502.92 / 0.66 / 502.26

BUY = ParsedTrade(
    order_id="100001", settlement_date=date(2026, 1, 15), transaction_type="BUY",
    symbol="ACME", exchange="XNAS", units=D("1.5000000"), unit_price=D("100.00"), currency="USD",
    gross_usd=D("150.00"), fee_usd=D("0.16"), wht_usd=D("0.00"), total_usd=D("150.16"),
    gross_thb=D("4950.00"), fee_thb=D("5.28"), wht_thb=D("0.00"), total_thb=D("4955.28"),
)
SEL = ParsedTrade(
    order_id="100002", settlement_date=date(2026, 1, 15), transaction_type="SEL",
    symbol="WIDG", exchange="XNYS", units=D("0.0012345"), unit_price=D("12345.67"), currency="USD",
    gross_usd=D("15.24"), fee_usd=D("0.02"), wht_usd=D("0.00"), total_usd=D("15.22"),
    gross_thb=D("502.92"), fee_thb=D("0.66"), wht_thb=D("0.00"), total_thb=D("502.26"),
)
# Summary for (BUY,): fee 5.28 = 4.93 ex VAT + 0.35 VAT
BUY_SUMMARY = ParsedSummary(
    total_buy=D("4955.28"), total_sell=D("0.00"), total_fee_ex_vat=D("4.93"),
    discount=D("0.00"), fee_after_discount=D("4.93"), vat=D("0.35"), wht=D("0.00"),
)
# Summary for (BUY, SEL): fee 5.28 + 0.66 = 5.94 = 5.55 + 0.39
BOTH_SUMMARY = ParsedSummary(
    total_buy=D("4955.28"), total_sell=D("502.26"), total_fee_ex_vat=D("5.55"),
    discount=D("0.00"), fee_after_discount=D("5.55"), vat=D("0.39"), wht=D("0.00"),
)
RATE = D("33.0000")


def doc(trades=(BUY,), summary=BUY_SUMMARY, rate=RATE) -> ParsedConfirmation:
    return ParsedConfirmation(
        trades=tuple(trades), summary=summary,
        tax_fx_rate=rate, tax_fx_date=None if rate is None else date(2026, 1, 14),
    )


def fails(parsed: ParsedConfirmation) -> ValidationError:
    with pytest.raises(ValidationError) as info:
        validate_confirmation(parsed)
    return info.value


def assert_fails(parsed, reason: ValidationFailure, detail: str) -> None:
    err = fails(parsed)
    assert err.reason is reason
    assert err.detail == detail


# ---------------------------------------------------------------- half_step

@pytest.mark.parametrize("value, expected", [
    (D("150.00"), D("0.005")),
    (D("0.00"), D("0.005")),
    (D("1.5000000"), D("0.00000005")),
    (D("33.0000"), D("0.00005")),
])
def test_half_step_follows_printed_digits(value, expected):
    assert half_step(value) == expected


# ---------------------------------------------------------------- happy path

def test_valid_single_buy_passes():
    assert validate_confirmation(doc()) is None


def test_valid_buy_and_sell_pass():
    assert validate_confirmation(doc(trades=(BUY, SEL), summary=BOTH_SUMMARY)) is None


def test_no_fx_rate_skips_fx_check():
    # THB side is consistent with itself (V4) but NOT with 150.00 x 33 -> only V5 could catch it
    odd_thb = replace(BUY, gross_thb=D("1.00"), total_thb=D("6.28"))
    summary = replace(BUY_SUMMARY, total_buy=D("6.28"))
    assert validate_confirmation(doc(trades=(odd_thb,), summary=summary, rate=None)) is None
    assert fails(doc(trades=(odd_thb,), summary=summary)).reason is ValidationFailure.FX_MISMATCH


def test_does_not_print(capsys):
    validate_confirmation(doc())
    with pytest.raises(ValidationError):
        validate_confirmation(doc(trades=(replace(BUY, total_usd=D("999.99")),)))
    assert capsys.readouterr() == ("", "")


# ------------------------------------------------------ V0, V1: whole document

@pytest.mark.parametrize("ttype", ["REW", "EXC", "EXP"])
def test_v0_unverified_type(ttype):
    assert_fails(doc(trades=(replace(BUY, transaction_type=ttype),)),
                 ValidationFailure.UNVERIFIED_TYPE, "row=1 field=transaction_type")


def test_v1_duplicate_order_id_reports_second_row():
    twin = replace(SEL, order_id=BUY.order_id)
    assert_fails(doc(trades=(BUY, twin), summary=BOTH_SUMMARY),
                 ValidationFailure.DUPLICATE_ORDER_IN_DOCUMENT, "row=2 field=order_id")


# ------------------------------------------------------------- V2: ranges

@pytest.mark.parametrize("field, bad", [
    ("units", D("0.0000000")),
    ("unit_price", D("0.00")),
    ("gross_usd", D("0.00")),
    ("fee_usd", D("-0.01")),
    ("wht_thb", D("-0.01")),
    ("total_thb", D("0.00")),
])
def test_v2_invalid_amount(field, bad):
    # V2 runs before the arithmetic checks, so the range error is the one reported
    assert_fails(doc(trades=(replace(BUY, **{field: bad}),)),
                 ValidationFailure.INVALID_AMOUNT, f"row=1 field={field}")


def test_v2_fx_rate_must_be_positive():
    assert_fails(doc(rate=D("0.0000")), ValidationFailure.INVALID_AMOUNT, "field=tax_fx_rate")


# ----------------------------------------------- V3: units x unit_price ~ gross_usd
# tol = |unit_price| x h(units) + |units| x h(unit_price) + h(gross_usd)

def test_v3_within_tolerance_passes():
    # 1.5001 x 100.00 = 150.01 -> off by 0.01, tol ~ 0.0125
    assert validate_confirmation(doc(trades=(replace(BUY, units=D("1.5001000")),))) is None


def test_v3_beyond_tolerance_fails():
    # 1.5002 x 100.00 = 150.02 -> off by 0.02
    assert_fails(doc(trades=(replace(BUY, units=D("1.5002000")),)),
                 ValidationFailure.ROW_ARITHMETIC_MISMATCH, "row=1 field=gross_usd")


# ------------------------------------------------- V4: total by transaction type
# BUY: gross + fee - wht · SEL: gross - fee - wht · tol = sum of the 4 half steps (0.02)

def test_v4_usd_within_tolerance_passes():
    # total_thb unchanged, so V4-THB and V5 still pass
    assert validate_confirmation(doc(trades=(replace(BUY, total_usd=D("150.18")),))) is None


def test_v4_usd_beyond_tolerance_fails():
    assert_fails(doc(trades=(replace(BUY, total_usd=D("150.19")),)),
                 ValidationFailure.ROW_ARITHMETIC_MISMATCH, "row=1 field=total_usd")


def test_v4_thb_mismatch_fails():
    bad = replace(BUY, total_thb=D("4955.31"))
    summary = replace(BUY_SUMMARY, total_buy=D("4955.31"))
    assert_fails(doc(trades=(bad,), summary=summary),
                 ValidationFailure.ROW_ARITHMETIC_MISMATCH, "row=1 field=total_thb")


def test_v4_sell_must_subtract_fee():
    # SEL priced with the BUY formula (gross + fee) is wrong
    wrong = replace(SEL, total_usd=D("15.26"), total_thb=D("503.58"))
    summary = replace(BOTH_SUMMARY, total_sell=D("503.58"))
    assert_fails(doc(trades=(BUY, wrong), summary=summary),
                 ValidationFailure.ROW_ARITHMETIC_MISMATCH, "row=2 field=total_usd")


def test_rows_checked_in_document_order():
    bad1 = replace(BUY, total_usd=D("999.99"))
    bad2 = replace(SEL, total_usd=D("999.99"))
    assert fails(doc(trades=(bad1, bad2), summary=BOTH_SUMMARY)).detail == "row=1 field=total_usd"


# ------------------------------------------------------------- V5: FX
# usd x rate ~ thb · tol = rate x h(usd) + |usd| x h(rate) + h(thb)
# for gross 150.00 at 33.0000: 0.165 + 0.0075 + 0.005 = 0.1775 THB

def test_v5_gross_within_tolerance_passes():
    # 150.00 x 33.0011 = 4950.165 -> off by 0.165
    assert validate_confirmation(doc(rate=D("33.0011"))) is None


def test_v5_gross_beyond_tolerance_fails():
    # 150.00 x 33.0013 = 4950.195 -> off by 0.195
    assert_fails(doc(rate=D("33.0013")), ValidationFailure.FX_MISMATCH, "row=1 field=gross_thb")


def test_v5_fee_mismatch_fails():
    # USD side still adds up (V4 ok), but 0.20 x 33 = 6.60 != 5.28
    bad = replace(BUY, fee_usd=D("0.20"), total_usd=D("150.20"))
    assert_fails(doc(trades=(bad,)), ValidationFailure.FX_MISMATCH, "row=1 field=fee_thb")


# --------------------------------------------------- V6-V9: rows vs page-2 summary
# tol = h(summary value) + sum of h(row values) -> 0.005 x (rows + 1)

def test_v6_total_sell_within_tolerance_passes():
    summary = replace(BOTH_SUMMARY, total_sell=D("502.27"))  # 1 SEL row -> tol 0.01
    assert validate_confirmation(doc(trades=(BUY, SEL), summary=summary)) is None


def test_v6_total_sell_beyond_tolerance_fails():
    summary = replace(BOTH_SUMMARY, total_sell=D("502.28"))
    assert_fails(doc(trades=(BUY, SEL), summary=summary),
                 ValidationFailure.SUMMARY_MISMATCH, "summary field=total_sell")


def test_v6_no_sell_rows_needs_zero_total_sell():
    summary = replace(BUY_SUMMARY, total_sell=D("10.00"))
    assert_fails(doc(summary=summary), ValidationFailure.SUMMARY_MISMATCH, "summary field=total_sell")


def test_v6_total_buy_matches_buy_rows():
    # confirmed on a real BUY statement (11 Dec): Total Buy = sum of BUY total_thb (net)
    summary = replace(BUY_SUMMARY, total_buy=D("1.00"))
    assert_fails(doc(summary=summary), ValidationFailure.SUMMARY_MISMATCH, "summary field=total_buy")


def test_v6_total_buy_is_net_not_gross():
    summary = replace(BUY_SUMMARY, total_buy=BUY.gross_thb)  # gross would be the wrong formula
    assert_fails(doc(summary=summary), ValidationFailure.SUMMARY_MISMATCH, "summary field=total_buy")


def test_v7_fee_after_discount_is_fee_minus_discount():
    summary = replace(BUY_SUMMARY, total_fee_ex_vat=D("5.03"))  # 5.03 - 0.00 != 4.93
    assert_fails(doc(summary=summary), ValidationFailure.SUMMARY_MISMATCH,
                 "summary field=fee_after_discount")


def test_v7_v8_discount_is_applied_before_vat():
    summary = replace(BUY_SUMMARY, total_fee_ex_vat=D("5.03"), discount=D("0.10"))  # 5.03 - 0.10 = 4.93
    assert validate_confirmation(doc(summary=summary)) is None


def test_v8_fee_split_rounding_off_by_one_cent_passes():
    # split rounding: 4.93 + 0.34 = 5.27 vs row fee 5.28 -> off by 0.01, tol 0.015
    summary = replace(BUY_SUMMARY, vat=D("0.34"))
    assert validate_confirmation(doc(summary=summary)) is None


def test_v8_fee_beyond_tolerance_fails():
    summary = replace(BUY_SUMMARY, vat=D("0.33"))  # 5.26 vs 5.28
    assert_fails(doc(summary=summary), ValidationFailure.SUMMARY_MISMATCH, "summary field=vat")


def test_v9_wht_matches_rows():
    summary = replace(BUY_SUMMARY, wht=D("0.50"))
    assert_fails(doc(summary=summary), ValidationFailure.SUMMARY_MISMATCH, "summary field=wht")


# ------------------------------------------------------------- error hygiene

@pytest.mark.parametrize("parsed", [
    doc(trades=(replace(BUY, total_usd=D("150.19")),)),
    doc(rate=D("33.0013")),
    doc(summary=replace(BUY_SUMMARY, wht=D("0.50"))),
])
def test_error_detail_has_no_values(parsed):
    err = fails(parsed)
    assert re.fullmatch(r"(row=\d+ |summary )?field=[a-z_]+", err.detail)
    for value in ("150", "4950", "33", "0.50"):
        assert value not in str(err)
