"""Generate the synthetic demo emails in tests/fixtures/demo/.

Every value is made up: fake broker, fake customer, fake orders, PDFs locked
with the fake test password from tests/pdf_factory.py. The numbers in each
statement are consistent with each other (like a real one) so validate checks
them for real -- except in the email that is broken on purpose.

The output is committed, so you only need this script to change the demo set:

    python scripts/make_demo_emls.py

PDF encryption uses a random salt, so re-running changes the bytes (not the content).
"""

from __future__ import annotations

import sys
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.pdf_factory import (  # noqa: E402
    FAKE_PASSWORD,
    FakeSummary,
    FakeTrade,
    make_dime_pdf,
)

OUT = ROOT / "tests" / "fixtures" / "demo"
SENDER = "Example Broker <no-reply@example.invalid>"
TO = "demo-user@example.invalid"

BUY = FakeTrade(order_id="900001")

SELL = FakeTrade(
    order_id="900002", settlement_date="20/01/2026", transaction_type="SEL",
    units="1.0000000", unit_price="120.00",
    gross_usd="120.00", fee_usd="0.13", wht_usd="0.00", total_usd="119.87",
    gross_thb="3,960.00", fee_thb="4.29", wht_thb="0.00", total_thb="3,955.71",
)
SELL_SUMMARY = FakeSummary(
    total_buy="0.00", total_sell="3,955.71",
    total_fee_ex_vat="4.01", discount="0.00", fee_after_discount="4.01", vat="0.28", wht="0.00",
)

# total_thb does not equal gross + fee - wht: validate must reject the whole statement
BAD_MATH = FakeTrade(order_id="900003", total_thb="4,999.99")
BAD_MATH_SUMMARY = FakeSummary(total_buy="4,999.99")

# (file name, day of month, subject, PDF bytes, what the pipeline should do)
EMAILS = [
    ("01-buy", 15, "Trade confirmation", make_dime_pdf(FAKE_PASSWORD, trades=(BUY,)),
     "parsed"),
    ("02-sell", 20, "Trade confirmation", make_dime_pdf(FAKE_PASSWORD, trades=(SELL,), summary=SELL_SUMMARY),
     "parsed"),
    ("03-wrong-password", 21, "Trade confirmation", make_dime_pdf("not-the-demo-password", trades=(BUY,)),
     "failed: wrong_password"),
    ("04-bad-arithmetic", 22, "Trade confirmation",
     make_dime_pdf(FAKE_PASSWORD, trades=(BAD_MATH,), summary=BAD_MATH_SUMMARY),
     "failed: row_arithmetic_mismatch"),
    ("05-duplicate-order", 23, "Trade confirmation (resent)", make_dime_pdf(FAKE_PASSWORD, trades=(BUY,)),
     "possible_duplicate: order 900001 already loaded from 01-buy"),
]


def build(name: str, day: int, subject: str, pdf: bytes, expected: str) -> bytes:
    msg = EmailMessage()
    msg["Message-ID"] = f"<demo-{name}@example.invalid>"
    msg["Date"] = format_datetime(datetime(2026, 1, day, 9, 0, tzinfo=timezone.utc))
    msg["From"] = SENDER
    msg["To"] = TO
    msg["Subject"] = f"[SYNTHETIC] {subject}"
    msg["X-Demo-Expected"] = expected
    msg.set_content(
        "Synthetic demo email for dime-transaction-email-pipeline.\n"
        "Not a real statement. The attached PDF holds made-up numbers only.\n"
    )
    msg.add_attachment(pdf, maintype="application", subtype="pdf", filename=f"{name}.pdf")
    return msg.as_bytes()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, day, subject, pdf, expected in EMAILS:
        path = OUT / f"{name}.eml"
        path.write_bytes(build(name, day, subject, pdf, expected))
        print(f"wrote {path.relative_to(ROOT)}  ({expected})")


if __name__ == "__main__":
    main()
