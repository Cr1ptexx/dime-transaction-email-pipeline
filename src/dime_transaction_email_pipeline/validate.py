"""Validate a ParsedConfirmation before it is loaded (docs/design-concept.md section 12).

The parser only checks that every value can be READ. This module checks that the
values MAKE SENSE together: ranges, per-row arithmetic, FX, and row totals vs the
page-2 summary. Pure: no DB, no printing, no file I/O, does not change its input.
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum

from dime_transaction_email_pipeline.parse import ParsedConfirmation

# Types whose arithmetic was checked against a real statement.
# REW / EXC / EXP have never been seen, so their sign rules are unknown.
VERIFIED_TYPES = frozenset({"BUY", "SEL"})


class ValidationFailure(str, Enum):
    """Reason codes stored with parse_status = 'failed'."""

    UNVERIFIED_TYPE = "unverified_type"                          # V0
    DUPLICATE_ORDER_IN_DOCUMENT = "duplicate_order_in_document"  # V1
    INVALID_AMOUNT = "invalid_amount"                            # V2
    ROW_ARITHMETIC_MISMATCH = "row_arithmetic_mismatch"          # V3, V4
    FX_MISMATCH = "fx_mismatch"                                  # V5
    SUMMARY_MISMATCH = "summary_mismatch"                        # V6-V9


class ValidationError(Exception):
    """Raised when a parsed confirmation fails a check.

    `detail` says WHERE ("row=2 field=total_thb", "summary field=wht",
    "field=tax_fx_rate"), never the value: it ends up in parse_error and logs.
    """

    def __init__(self, reason: ValidationFailure, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason.value}: {detail}" if detail else reason.value)


def half_step(value: Decimal) -> Decimal:
    """Half of the last printed digit: Decimal("150.00") -> 0.005, Decimal("1.5000000") -> 0.00000005.

    A printed value was rounded to that digit, so it is at most this far from the true value.
    """
    v = Decimal(value).as_tuple()
    frac = Decimal(10)**v.exponent/Decimal(2)
    return frac

#helper function
def _require(ok: bool, reason: ValidationFailure, detail: str) -> None:
    if not ok:
        raise ValidationError(reason , detail)


def _close(computed: Decimal, printed: Decimal, tol: Decimal) -> bool:
    x = abs(computed-printed)
    return(x<=tol)


def validate_confirmation(parsed: ParsedConfirmation) -> None:
    """Return None if every check passes, else raise ValidationError for the FIRST failure.

    Check order (formulas and tolerances: docs/design-concept.md section 12):
      1. V0, V1 on the whole document
      2. each row in document order: V2 -> V3 -> V4 -> V5
      3. summary: V6 -> V7 -> V8 -> V9
    """
    trades = parsed.trades
    s = parsed.summary
    rate = parsed.tax_fx_rate
    found = []
    h = half_step
    POSITIVE = ("units", "unit_price", "gross_usd", "gross_thb", "total_usd", "total_thb")
    NON_NEGATIVE = ("fee_usd", "fee_thb", "wht_usd", "wht_thb")
    buys  = [t.total_thb for t in parsed.trades if t.transaction_type == "BUY"]
    sells = [t.total_thb for t in parsed.trades if t.transaction_type == "SEL"]
    fees  = [t.fee_thb   for t in parsed.trades]
    whts  = [t.wht_thb   for t in parsed.trades]
    for i, t in enumerate(parsed.trades, start=1):
        if t.transaction_type not in VERIFIED_TYPES:
            raise ValidationError(ValidationFailure.UNVERIFIED_TYPE , f"row={i} field=transaction_type")
        if t.order_id in found:
            raise ValidationError(ValidationFailure.DUPLICATE_ORDER_IN_DOCUMENT , f"row={i} field=order_id")
        else: 
            found.append(t.order_id)
    #Zone 
    if rate is not None:
        if rate <= 0:
            raise ValidationError(ValidationFailure.INVALID_AMOUNT , f"field=tax_fx_rate")
    for i, t in enumerate(parsed.trades, start=1):
        for section in POSITIVE:
            curCol = getattr(t, section)
            _require(curCol > 0, ValidationFailure.INVALID_AMOUNT, f"row={i} field={section}")
        for nsection in NON_NEGATIVE:
            curCol = getattr(t , nsection)
            _require(curCol >= 0, ValidationFailure.INVALID_AMOUNT, f"row={i} field={nsection}")
        #v3 validate func
        a = t.units
        b = t.unit_price
        c = t.gross_usd
        tol = abs(b)*h(a) + abs(a)*h(b) + h(c)
        _require(_close(t.unit_price*t.units , t.gross_usd, tol), ValidationFailure.ROW_ARITHMETIC_MISMATCH, f"row={i} field=gross_usd")
        #v4 validate func
        if t.transaction_type == "BUY":
            sign = 1
        elif t.transaction_type == "SEL":
            sign = -1
        usdForm = t.gross_usd + sign*t.fee_usd - t.wht_usd
        tol = h(t.gross_usd) + h(t.fee_usd) + h(t.wht_usd) + h(t.total_usd)
        _require(_close(usdForm, t.total_usd, tol), ValidationFailure.ROW_ARITHMETIC_MISMATCH, f"row={i} field=total_usd")
        thbForm = t.gross_thb + sign*t.fee_thb - t.wht_thb
        tol = h(t.gross_thb) + h(t.fee_thb) + h(t.wht_thb) + h(t.total_thb)
        _require(_close(thbForm, t.total_thb, tol), ValidationFailure.ROW_ARITHMETIC_MISMATCH, f"row={i} field=total_thb")   
        # gross_usd × rate ≈ gross_thb
        if rate is not None:
            a = t.gross_usd
            b = rate
            c = t.gross_thb
            tol = abs(b)*h(a) + abs(a)*h(b) + h(c)
            _require(_close(a*b, c, tol), ValidationFailure.FX_MISMATCH, f"row={i} field=gross_thb")

            # fee_usd × rate ≈ fee_thb
            a = t.fee_usd
            c = t.fee_thb
            tol = abs(b)*h(a) + abs(a)*h(b) + h(c)
            _require(_close(a*b, c, tol), ValidationFailure.FX_MISMATCH, f"row={i} field=fee_thb")
    #validate V6-V9
    computed = sum(buys , Decimal(0))
    tol = h(s.total_buy) + sum((h(x) for x in buys) , Decimal(0))
    _require(_close(computed, s.total_buy, tol),
             ValidationFailure.SUMMARY_MISMATCH, "summary field=total_buy")
    computed = sum(sells , Decimal(0))
    tol = h(s.total_sell) + sum((h(x) for x in sells) , Decimal(0))
    _require(_close(computed, s.total_sell, tol),
             ValidationFailure.SUMMARY_MISMATCH, "summary field=total_sell")
    #v7
    computed = s.total_fee_ex_vat-s.discount
    tol = h(s.total_fee_ex_vat) + h(s.fee_after_discount) + h(s.discount)
    _require(_close(computed, s.fee_after_discount, tol), ValidationFailure.SUMMARY_MISMATCH, "summary field=fee_after_discount")

    computed = s.fee_after_discount + s.vat
    tol = h(s.fee_after_discount) + h(s.vat) + sum((h(x) for x in fees), Decimal(0))
    _require(_close(computed, sum(fees,Decimal(0)) , tol), ValidationFailure.SUMMARY_MISMATCH, "summary field=vat")

    #v9
    computed = sum((wht for wht in whts), Decimal(0))
    tol = sum((h(wht) for wht in whts), Decimal(0)) + h(s.wht)
    _require(_close(computed, s.wht , tol), ValidationFailure.SUMMARY_MISMATCH, "summary field=wht")
