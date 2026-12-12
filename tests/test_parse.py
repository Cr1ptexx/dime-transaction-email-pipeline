"""Tests for the Dime confirmation parser. Synthetic data only (tests/pdf_factory.py)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from dime_transaction_email_pipeline.decrypt import decrypt_pdf
from dime_transaction_email_pipeline.parse import (
    ParseError,
    ParseFailure,
    parse_confirmation,
    parse_confirmation_text,
)
from tests.pdf_factory import (
    FAKE_PASSWORD,
    FakeFx,
    FakeSummary,
    FakeTrade,
    make_dime_pdf,
    make_dime_text,
    make_pdf,
)

SELL = FakeTrade(
    order_id="100002", settlement_date="05/11/2026", transaction_type="SEL",
    symbol="WIDG", exchange="XNYS", units="0.0012345", unit_price="12,345.67",
    gross_usd="15.24", fee_usd="0.02", wht_usd="0.00", total_usd="15.22",
    gross_thb="502.92", fee_thb="0.66", wht_thb="0.00", total_thb="502.26",
)


def parse_err(text: str) -> ParseError:
    with pytest.raises(ParseError) as info:
        parse_confirmation_text(text)
    return info.value


# ---------------------------------------------------------------- happy path

def test_single_buy_all_fields():
    trades = parse_confirmation_text(make_dime_text()).trades
    assert len(trades) == 1  # legend lines "BUY ซื้อหลักทรัพย์ (Buy)" are not orders
    t = trades[0]
    assert t.order_id == "100001"
    assert t.settlement_date == date(2026, 1, 15)
    assert t.transaction_type == "BUY"
    assert t.symbol == "ACME"
    assert t.exchange == "XNAS"
    assert t.units == Decimal("1.5000000")
    assert t.unit_price == Decimal("100.00")
    assert t.currency == "USD"
    assert (t.gross_usd, t.fee_usd, t.wht_usd, t.total_usd) == (
        Decimal("150.00"), Decimal("0.16"), Decimal("0.00"), Decimal("150.16"))
    assert (t.gross_thb, t.fee_thb, t.wht_thb, t.total_thb) == (
        Decimal("4950.00"), Decimal("5.28"), Decimal("0.00"), Decimal("4955.28"))


def test_money_fields_are_decimal_not_float():
    t = parse_confirmation_text(make_dime_text()).trades[0]
    for name in ("units", "unit_price", "gross_usd", "fee_usd", "wht_usd", "total_usd",
                 "gross_thb", "fee_thb", "wht_thb", "total_thb"):
        assert type(getattr(t, name)) is Decimal, name


def test_values_keep_printed_precision():
    # "as printed": 1.5000000 keeps its 7 decimals, 0.00 keeps 2 (no rounding, no float)
    t = parse_confirmation_text(make_dime_text()).trades[0]
    assert t.units.as_tuple().exponent == -7
    assert t.wht_thb.as_tuple().exponent == -2


def test_multiple_orders_in_document_order():
    third = replace(FakeTrade(), order_id="100003", symbol="ZETA")
    trades = parse_confirmation_text(make_dime_text(trades=(FakeTrade(), SELL, third))).trades
    assert [t.order_id for t in trades] == ["100001", "100002", "100003"]
    assert [t.transaction_type for t in trades] == ["BUY", "SEL", "BUY"]


def test_sell_row_thousands_separator_and_small_units():
    t = parse_confirmation_text(make_dime_text(trades=(SELL,))).trades[0]
    assert t.unit_price == Decimal("12345.67")
    assert t.units == Decimal("0.0012345")
    assert t.exchange == "XNYS"


def test_date_is_day_first():
    t = parse_confirmation_text(make_dime_text(trades=(SELL,))).trades[0]
    assert t.settlement_date == date(2026, 11, 5)  # 05/11 = 5 Nov, not 11 May


@pytest.mark.parametrize("ttype", ["BUY", "SEL", "REW", "EXC", "EXP"])
def test_all_known_transaction_types(ttype):
    t = parse_confirmation_text(make_dime_text(trades=(replace(FakeTrade(), transaction_type=ttype),))).trades[0]
    assert t.transaction_type == ttype


def test_summary_each_field_from_its_own_label():
    # every value different -> mixing up two labels is caught
    summary = FakeSummary(total_buy="1,000.01", total_sell="2,000.02", total_fee_ex_vat="30.03",
                          discount="4.04", fee_after_discount="25.99", vat="1.82", wht="0.07")
    s = parse_confirmation_text(make_dime_text(summary=summary)).summary
    assert s.total_buy == Decimal("1000.01")
    assert s.total_sell == Decimal("2000.02")
    assert s.total_fee_ex_vat == Decimal("30.03")  # not "Total Fee After Discount"
    assert s.discount == Decimal("4.04")            # value sits on its own line
    assert s.fee_after_discount == Decimal("25.99")
    assert s.vat == Decimal("1.82")                  # "Total Vat" is at the END of a left-column line
    assert s.wht == Decimal("0.07")


def test_tax_fx_rate_and_date():
    c = parse_confirmation_text(make_dime_text(fx=FakeFx(rate="34.1234", date_en="03 March 2026")))
    assert c.tax_fx_rate == Decimal("34.1234")
    assert c.tax_fx_date == date(2026, 3, 3)  # from the English line, not the Thai (B.E.) one


def test_missing_fx_block():
    # every real statement prints the FX line: not finding it means the layout changed
    err = parse_err(make_dime_text(fx=None))
    assert err.reason is ParseFailure.MISSING_FX
    assert err.detail == "field=tax_fx_rate"


def test_missing_fx_date():
    text = "\n".join(l for l in make_dime_text().splitlines() if "as of" not in l)
    err = parse_err(text)
    assert err.reason is ParseFailure.MISSING_FX
    assert err.detail == "field=tax_fx_date"


def test_header_date_line_is_not_an_order():
    result = parse_confirmation_text(make_dime_text())
    assert [t.order_id for t in result.trades] == ["100001"]


def test_parse_text_prints_nothing(capsys):
    parse_confirmation_text(make_dime_text())
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


# -------------------------------------------------------------------- errors

@pytest.mark.parametrize("text", ["", "   \n\n  "])
def test_no_text(text):
    assert parse_err(text).reason is ParseFailure.NO_TEXT


def test_no_trades():
    assert parse_err(make_dime_text(trades=())).reason is ParseFailure.NO_TRADES


def test_bad_date_is_malformed_row():
    bad = replace(FakeTrade(), settlement_date="31/02/2026")
    err = parse_err(make_dime_text(trades=(bad,)))
    assert err.reason is ParseFailure.MALFORMED_ROW
    assert "row=1" in err.detail and "field=settlement_date" in err.detail


def test_bad_number_is_malformed_row():
    bad = replace(FakeTrade(), gross_thb="4,9x0.00")
    err = parse_err(make_dime_text(trades=(bad,)))
    assert err.reason is ParseFailure.MALFORMED_ROW
    assert "field=gross_thb" in err.detail


def test_bad_second_row_fails_whole_document():
    # never return the good row and silently drop the bad one
    bad = replace(SELL, units="abc")
    err = parse_err(make_dime_text(trades=(FakeTrade(), bad)))
    assert err.reason is ParseFailure.MALFORMED_ROW
    assert "row=2" in err.detail and "field=units" in err.detail


def test_missing_thb_line_is_malformed_row():
    text = make_dime_text().replace("[XNAS] 4,950.00 5.28 0.00 4,955.28\n", "")
    assert parse_err(text).reason is ParseFailure.MALFORMED_ROW


def test_unknown_transaction_type():
    bad = replace(FakeTrade(), transaction_type="XYZ")
    assert parse_err(make_dime_text(trades=(bad,))).reason is ParseFailure.UNKNOWN_TRANSACTION_TYPE


def test_unsupported_currency():
    bad = replace(FakeTrade(), currency="EUR")
    assert parse_err(make_dime_text(trades=(bad,))).reason is ParseFailure.UNSUPPORTED_CURRENCY


def test_missing_summary():
    assert parse_err(make_dime_text(summary=None)).reason is ParseFailure.MISSING_SUMMARY


def test_error_message_has_no_values():
    # parse_error and logs must not carry amounts or dates from the document
    bad = replace(FakeTrade(), settlement_date="31/02/2026", gross_usd="777.77")
    err = parse_err(make_dime_text(trades=(bad,)))
    assert "31/02/2026" not in str(err)
    assert "777.77" not in str(err)


# ------------------------------------------------------------ PDF end-to-end

def test_pdf_matches_text_result():
    from_pdf = parse_confirmation(make_dime_pdf(trades=(FakeTrade(), SELL)))
    from_text = parse_confirmation_text(make_dime_text(trades=(FakeTrade(), SELL)))
    assert from_pdf.trades == from_text.trades
    assert from_pdf.summary == from_text.summary
    assert from_pdf.tax_fx_rate == from_text.tax_fx_rate
    assert from_pdf.tax_fx_date == from_text.tax_fx_date


def test_decrypt_then_parse():
    encrypted = make_dime_pdf(password=FAKE_PASSWORD)
    c = parse_confirmation(decrypt_pdf(encrypted, FAKE_PASSWORD))
    assert [t.order_id for t in c.trades] == ["100001"]


def test_pdf_without_text():
    assert pytest.raises(ParseError, parse_confirmation, make_pdf(text="")).value.reason is ParseFailure.NO_TEXT
