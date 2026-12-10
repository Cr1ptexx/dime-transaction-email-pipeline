from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum
from io import BytesIO

import pdfplumber

TRANSACTION_TYPES = frozenset({"BUY", "SEL", "REW", "EXC", "EXP"})


class ParseFailure(str, Enum):
    """Reason codes stored with parse_status = 'failed'."""

    NO_TEXT = "no_text"                              # PDF has no extractable text (image-only -> would need OCR)
    NO_TRADES = "no_trades"                          # text found but no Order History rows
    MALFORMED_ROW = "malformed_row"                  # a row was found but a field does not parse
    UNKNOWN_TRANSACTION_TYPE = "unknown_transaction_type"
    UNSUPPORTED_CURRENCY = "unsupported_currency"    # trade currency is not USD
    MISSING_SUMMARY = "missing_summary"              # summary block (THB totals) not found
    MISSING_FX = "missing_fx"                        # "THB/USD = ..." or its "as of" date not found


class ParseError(Exception):
    """Raised when a confirmation cannot be parsed.

    `detail` says WHERE it failed (e.g. "row=2 field=unit"), never the value itself:
    it ends up in parse_error and logs, which must not hold amounts or personal data.
    """

    def __init__(self, reason: ParseFailure, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason.value}: {detail}" if detail else reason.value)


@dataclass(frozen=True, kw_only=True)
class ParsedTrade:
    """One row of the Order History table, values exactly as printed (no recomputing)."""

    order_id: str
    settlement_date: date
    transaction_type: str        # one of TRANSACTION_TYPES
    symbol: str                  # e.g. "AAPL"
    exchange: str                # e.g. "XNAS" (without brackets)
    units: Decimal               # up to 7 decimals, fractional shares allowed
    unit_price: Decimal
    currency: str                # "USD" for now
    gross_usd: Decimal
    gross_thb: Decimal
    fee_usd: Decimal             # fee including VAT
    fee_thb: Decimal
    wht_usd: Decimal             # withholding tax
    wht_thb: Decimal
    total_usd: Decimal
    total_thb: Decimal


@dataclass(frozen=True, kw_only=True)
class ParsedSummary:
    """Document totals, all in THB."""

    total_buy: Decimal
    total_sell: Decimal
    total_fee_ex_vat: Decimal
    discount: Decimal
    fee_after_discount: Decimal
    vat: Decimal
    wht: Decimal


@dataclass(frozen=True, kw_only=True)
class ParsedConfirmation:
    trades: tuple[ParsedTrade, ...]      # at least one, in document order
    summary: ParsedSummary
    # Page 2 "THB/USD = x.xxxx": BOT average buying transfer rate used for TAX reporting.
    # NOT the rate Dime actually converted at (its spread is outside this document).
    tax_fx_rate: Decimal | None = None   # THB per 1 USD, if printed
    tax_fx_date: date | None = None      # "as of" date of that rate (read from the English line)
#helper functions
def _decimal(s , row , field) -> Decimal:
    try:
        value = Decimal(s.strip().replace("," , ""))
    except InvalidOperation:
        raise ParseError(ParseFailure.MALFORMED_ROW, f"row={row} field={field}") from None
    if not value.is_finite():
        raise ParseError(ParseFailure.MALFORMED_ROW, f"row={row} field={field}")
    return value

def _date(s, row, field):
    try:
        [day,month,year] = s.split("/")
        d = int(day)
        m = int(month)
        y = int(year)
        return date(y, m, d)
    except ValueError:
        raise ParseError(ParseFailure.MALFORMED_ROW, f"row={row} field={field}") from None
        
def _is_number(s: str) -> bool:
    try:
        return Decimal(s.replace(",", "")).is_finite()
    except InvalidOperation:
        return False
#end of helper function
def _parse_trade(top, bottom, row):
    tokens_top = top.split()
    tokens_bottom = bottom.split()
    if len(tokens_top) != 11 or len(tokens_bottom) != 5 or not (tokens_bottom[0].startswith("[") and tokens_bottom[0].endswith("]")):
        raise ParseError(ParseFailure.MALFORMED_ROW, f"row={row}")
    [order_id, date_s, type_s, symbol, unit_s, price_s, ccy, g_usd, f_usd, w_usd, t_usd] = tokens_top
    [exch, g_thb, f_thb, w_thb, t_thb] = tokens_bottom
    if type_s not in TRANSACTION_TYPES :
        raise ParseError(ParseFailure.UNKNOWN_TRANSACTION_TYPE, f"row={row}")
    if ccy != "USD":
        raise ParseError(ParseFailure.UNSUPPORTED_CURRENCY, f"row={row}")
    exch = exch.strip("[]")
    raw_numbers = {
    "units": unit_s,
    "unit_price": price_s,
    "gross_usd": g_usd,
    "fee_usd": f_usd,
    "wht_usd": w_usd,
    "total_usd": t_usd,
    "gross_thb": g_thb,
    "fee_thb": f_thb,
    "wht_thb": w_thb,
    "total_thb": t_thb,
    }
    numbers = {}
    for name, value in raw_numbers.items():
        numbers[name] = _decimal(value, row, name)
    date_s = _date(date_s , row , "settlement_date")
    return ParsedTrade(
        order_id=order_id,
        settlement_date=date_s,
        transaction_type=type_s,
        symbol=symbol,
        exchange=exch,
        currency=ccy,
        **numbers,
    )
        
def looks_like_order_top(line: str) -> bool:
    tokens = line.split()
    if len(tokens) < 2:
        return False
    if "/" in tokens[0]:
        return False
    d = tokens[1]
    if len(d) != 10 or d[2] != "/" or d[5] != "/":
        return False
    return (d[0:2] + d[3:5] + d[6:10]).isdigit()

def parse_confirmation_text(text: str) -> ParsedConfirmation:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        raise ParseError(ParseFailure.NO_TEXT, "")
    trades = []
    i = 0
    while i < len(lines):
        if looks_like_order_top(lines[i]):
            row = len(trades) + 1
            if i + 1 >= len(lines):
                raise ParseError(ParseFailure.MALFORMED_ROW, f"row={row}")
            trades.append(_parse_trade(lines[i], lines[i + 1], row))
            i += 2
        else:
            i += 1

    if not trades:
        raise ParseError(ParseFailure.NO_TRADES, "")
    #หา summary and fx_rate , fx_date
    summary = _parse_summary(lines)
    fx_rate, fx_date = _parse_fx(lines)
    return ParsedConfirmation(
        trades=tuple(trades),
        summary=summary,
        tax_fx_rate=fx_rate,
        tax_fx_date=fx_date,
    )

def _parse_summary(lines):
    labels = {
        "Total Buy": "total_buy",
        "Total Sell": "total_sell",
        "Total Fee (Exclude VAT)": "total_fee_ex_vat",
        "Discount": "discount",
        "Total Fee After Discount": "fee_after_discount",
        "Total Vat": "vat",
        "Withholding Tax": "wht",
    }
    ordered = sorted(labels.items(), key=lambda kv: -len(kv[0]))

    found = {}
    prev_number = None

    for line in lines:
        tokens = line.split()
        if not tokens:
            continue

        for label, field in ordered:
            if line.endswith(label):
                if prev_number is not None:
                    found[field] = _decimal(prev_number, 0, field)
                break

        prev_number = tokens[-1] if _is_number(tokens[-1]) else None

    if len(found) != len(labels):
        raise ParseError(ParseFailure.MISSING_SUMMARY, "")

    return ParsedSummary(**found)
def _parse_fx(lines):
    rate = None 
    fx_date = None
    MONTHS = {
        "January": 1,
        "February": 2,
        "March": 3,
        "April": 4,
        "May": 5,
        "June": 6,
        "July": 7,
        "August": 8,
        "September": 9,
        "October": 10,
        "November": 11,
        "December": 12,
    }
    for line in lines:
        if line.startswith("THB/USD"):
            part = line.split("=",1)
            if(len(part) < 2):
                raise ParseError(ParseFailure.MALFORMED_ROW, "field=tax_fx_rate")
            rate = _decimal(part[1],0,"tax_fx_rate")
        if "as of" in line:
            part = line.split("as of", 1)[1].split()
            try:
                day, month_name, year = part[:3]
                fx_date = date(int(year) , MONTHS[month_name], int(day))
            except (KeyError , ValueError):
                raise ParseError(ParseFailure.MALFORMED_ROW, "field=tax_fx_date") from None
    if rate is None:
        raise ParseError(ParseFailure.MISSING_FX, "field=tax_fx_rate")
    if fx_date is None:
        raise ParseError(ParseFailure.MISSING_FX, "field=tax_fx_date")
    return rate, fx_date

def parse_confirmation(pdf_bytes: bytes) -> ParsedConfirmation:
    """Decrypted PDF bytes -> ParsedConfirmation.

    Thin wrapper: extract_text() of every page, joined with "\n", -> parse_confirmation_text.
    """
    with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    if not text.strip():
        raise ParseError(ParseFailure.NO_TEXT, "")
    return parse_confirmation_text(text)