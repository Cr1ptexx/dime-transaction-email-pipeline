"""Build synthetic PDFs for tests. No real Dime data, fake passwords only."""

from __future__ import annotations

import io

import pikepdf

FAKE_PASSWORD = "test-pass-1234"


def make_pdf(text: str = "SYNTHETIC DIME STATEMENT", password: str | None = None) -> bytes:
    """One-page PDF containing `text`. Encrypted with AES-256 if `password` is given."""
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    font = pdf.make_indirect(
        pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1,
                           BaseFont=pikepdf.Name.Helvetica)
    )
    page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    page.Contents = pdf.make_stream(f"BT /F1 12 Tf 50 780 Td ({safe}) Tj ET".encode("latin-1"))

    buf = io.BytesIO()
    if password is None:
        pdf.save(buf)
    else:
        pdf.save(buf, encryption=pikepdf.Encryption(user=password, owner=password + "-owner", R=6))
    return buf.getvalue()


# --------------------------------------------------------------------------
# Synthetic Dime-style trade confirmation (layout only, every value is fake)
# --------------------------------------------------------------------------
# The line structure mirrors what pdfplumber.extract_text() returned for a real
# Dime PDF (dump of 9 Dec 2026, digits masked): see docs/design-concept.md §10.
# Legal text is NOT copied; left-column filler is our own, but keeps the trap
# (numbers on the same line as the summary values).

from dataclasses import dataclass  # noqa: E402

SYNTHETIC_BANNER = "SYNTHETIC TEST DOCUMENT - NOT A REAL STATEMENT"


@dataclass(frozen=True, kw_only=True)
class FakeTrade:
    """One order row, every value as the PDF would print it (strings)."""

    order_id: str = "100001"
    settlement_date: str = "15/01/2026"
    transaction_type: str = "BUY"
    symbol: str = "ACME"
    exchange: str = "XNAS"
    units: str = "1.5000000"
    unit_price: str = "100.00"
    currency: str = "USD"
    gross_usd: str = "150.00"
    fee_usd: str = "0.16"
    wht_usd: str = "0.00"
    total_usd: str = "150.16"
    gross_thb: str = "4,950.00"
    fee_thb: str = "5.28"
    wht_thb: str = "0.00"
    total_thb: str = "4,955.28"


@dataclass(frozen=True, kw_only=True)
class FakeSummary:
    total_buy: str = "4,955.28"   # = total_thb of the BUY row (net, incl. fee), like real statements
    total_sell: str = "0.00"
    total_fee_ex_vat: str = "4.93"
    discount: str = "0.00"
    fee_after_discount: str = "4.93"
    vat: str = "0.35"
    wht: str = "0.00"


@dataclass(frozen=True, kw_only=True)
class FakeFx:
    rate: str = "33.0000"
    date_en: str = "14 January 2026"
    date_th: str = "14 มกราคม 2569"


Line = tuple[str, str]  # (left column, right column) printed on the same y


def dime_pages(
    trades: tuple[FakeTrade, ...] = (FakeTrade(),),
    summary: FakeSummary | None = FakeSummary(),
    fx: FakeFx | None = FakeFx(),
) -> list[list[Line]]:
    """Page/line layout of a synthetic confirmation. `None` drops that block."""
    page1: list[Line] = [
        (SYNTHETIC_BANNER, ""),
        ("Example Securities Co., Ltd.  Confirmation Note / Receipt / Tax Invoice", ""),
        ("Customer: Test Customer   Account No. 0000000", ""),
        ("01/12/2026 01/12/2026", ""),
        ("Effective Date Issue Date", ""),
        ("Order ID Settlement Date Transaction Type Securities Unit", ""),
        ("[Exchange] CCY CCY CCY CCY", ""),
        ("CCY CCY THB1 THB1 THB1 THB1", ""),
    ]
    for t in trades:
        page1.append((f"{t.order_id} {t.settlement_date} {t.transaction_type} {t.symbol} {t.units} "
                      f"{t.unit_price} {t.currency} {t.gross_usd} {t.fee_usd} {t.wht_usd} {t.total_usd}", ""))
        page1.append((f"[{t.exchange}] {t.gross_thb} {t.fee_thb} {t.wht_thb} {t.total_thb}", ""))
    page1.append(("Test Customer แผ่นที่ / Page 1 /2", ""))

    page2: list[Line] = []
    if summary is not None:
        s = summary
        page2 += [
            ("", f"รวมมูลค่าซื้อ (THB) {s.total_buy}"),
            ("", "Total Buy"),
            ("Other fees include*", f"รวมมูลค่าขาย (THB) {s.total_sell}"),
            ("", "Total Sell"),
            ("1. Exchange fee at 0.00278% of the value of sell orders.", ""),
            ("2. Activity fee 0.000166 USD per share, min 0.01 USD", f"ค่าธรรมเนียมไม่รวมภาษีมูลค่าเพิ่ม {s.total_fee_ex_vat}"),
            ("", "Total Fee (Exclude VAT)"),
            ("3. Issuer fee between 0.01 USD and 0.05 USD per share.", ""),
            ("", "ส่วนลด (THB)"),
            ("", s.discount),
            ("", "Discount"),
            ("Amounts exclude the other fees above, e.g. 1.25 USD.", f"ไม่รวมภาษีมูลค่าเพิ่ม (THB) {s.fee_after_discount}"),
            ("", "Total Fee After Discount"),
            ("", "(Exclude VAT)"),
            ("4. Audit fee at 0.01 USD per order.", f"ภาษีมูลค่าเพิ่ม (THB) {s.vat}"),
            ("5. Clearing fee at 0.025 USD per contract. Total Vat", ""),
            ("6. Regulatory fee at 0.00145 USD per contract.", f"ภาษีหัก ณ ที่จ่าย (THB) {s.wht}"),
            ("7. Fees may change, see 2.50 USD example. Withholding Tax", ""),
        ]
    if fx is not None:
        page2 += [
            ("1", ""),
            (f"คำนวณภาษีโดยใช้อัตราแลกเปลี่ยนอ้างอิง BOT {fx.date_th}", ""),
            ("1", ""),
            (f"Tax uses the BOT average buying transfer rate as of {fx.date_en}", ""),
            (f"THB/USD = {fx.rate}", ""),
        ]
    page2 += [
        ("Client receipt/payment by Offshore Account 00000000000", ""),
        ("BUY ซื้อหลักทรัพย์ (Buy)", ""),
        ("SEL ขายหลักทรัพย์ (Sell)", ""),
        ("REW ได้รับหลักทรัพย์เป็นรางวัล (Reward)", ""),
        ("EXC ใช้สิทธิ์ซื้อหลักทรัพย์ (Exercise Call Options)", ""),
        ("EXP ใช้สิทธิ์ขายหลักทรัพย์ (Exercise Put Options)", ""),
        ("Test Customer แผ่นที่ / Page 2 /2", ""),
    ]
    return [page1, page2]


def _join(line: Line) -> str:
    return " ".join(part for part in line if part)


def make_dime_text(**kwargs) -> str:
    """Text as extract_text() would give it, all pages joined with newlines. Thai kept."""
    return "\n".join(_join(ln) for page in dime_pages(**kwargs) for ln in page)


def _latin1(text: str) -> str:
    # Helvetica (Type1, built in) has no Thai glyphs -> drop them in the PDF version.
    kept = "".join(c for c in text if ord(c) < 256)
    return " ".join(kept.split())


def make_dime_pdf(password: str | None = None, **kwargs) -> bytes:
    """2-page PDF laid out like a Dime confirmation (Thai text removed, see _latin1)."""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1,
                           BaseFont=pikepdf.Name.Helvetica)
    )
    for lines in dime_pages(**kwargs):
        page = pdf.add_blank_page(page_size=(842, 595))  # landscape A4, room for 2 columns
        page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
        ops = []
        y = 560
        for left, right in lines:
            for x, part in ((30, left), (520, right)):
                part = _latin1(part)
                if part:
                    safe = part.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                    ops.append(f"BT /F1 9 Tf {x} {y} Td ({safe}) Tj ET")
            y -= 13
        page.Contents = pdf.make_stream("\n".join(ops).encode("latin-1"))

    buf = io.BytesIO()
    if password is None:
        pdf.save(buf)
    else:
        pdf.save(buf, encryption=pikepdf.Encryption(user=password, owner=password + "-owner", R=6))
    return buf.getvalue()

