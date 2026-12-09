"""Print what pdfplumber sees in a Dime PDF, with personal data masked.

Use this to design the parser without copying real values anywhere:
    python scripts/dump_pdf_layout.py path/to/statement.pdf

- The PDF password is read from .env (DIME_PDF_PASSWORD); decryption is in memory.
- Output goes to the terminal only. Nothing is written to disk.
- Every digit becomes 9 (number *format* stays: 9,999.99 / 99/99/9999).
- Lines above the first line containing --start-marker on page 1 are hidden
  (customer header: name, address, account no.).
- Page footer lines ("... แผ่นที่ / Page 1 /2", which carry the customer's name)
  are hidden too.
- Still READ the output before pasting it anywhere: names elsewhere in free
  text are NOT masked automatically. Delete them by hand.
"""

from __future__ import annotations

import argparse
import io
import re
import sys
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from dime_transaction_email_pipeline.config import load_settings  # noqa: E402
from dime_transaction_email_pipeline.decrypt import decrypt_pdf  # noqa: E402

DIGIT = re.compile(r"\d")
# page footer carries the customer's name, e.g. "<name> แผ่นที่ / Page 1 /2"
FOOTER = re.compile(r"แผ่นที่|Page\s*\d+\s*/\s*\d+", re.IGNORECASE)


def mask(text: str | None) -> str:
    return DIGIT.sub("9", text or "")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--start-marker", default="Order",
                    help="hide page-1 lines before the first line containing this text (default: Order)")
    args = ap.parse_args()

    data = decrypt_pdf(args.pdf.read_bytes(), load_settings().pdf_password)

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        print(f"pages: {len(pdf.pages)}")
        for n, page in enumerate(pdf.pages, start=1):
            lines = (page.extract_text() or "").splitlines()
            if n == 1:
                cut = next((i for i, ln in enumerate(lines) if args.start_marker in ln), None)
                if cut is None:  # marker missing: hide the whole page rather than leak the header
                    print(f"[page 1: marker {args.start_marker!r} not found, all {len(lines)} lines hidden]")
                    cut = len(lines)
                elif cut:
                    print(f"[page 1: {cut} header lines hidden]")
                lines = lines[cut:]

            footer = [i for i, ln in enumerate(lines) if FOOTER.search(ln)]
            if footer:
                print(f"[page {n}: {len(footer)} footer line(s) hidden]")
                lines = [ln for i, ln in enumerate(lines) if i not in footer]

            print(f"\n===== page {n}: extract_text() ({len(lines)} lines) =====")
            for i, ln in enumerate(lines):
                print(f"{i:3}| {mask(ln)}")

            tables = page.extract_tables()
            if n == 1:  # header block may be a table too: skip tables before the marker
                first = next((t for t, tb in enumerate(tables)
                              if any(args.start_marker in (c or "") for row in tb for c in row)), len(tables))
                if first:
                    print(f"[page 1: {first} table(s) before marker hidden]")
                tables = tables[first:]
            print(f"\n----- page {n}: extract_tables() -> {len(tables)} table(s) -----")
            for t, table in enumerate(tables):
                print(f"table {t}: {len(table)} rows")
                for r, row in enumerate(table):
                    # repr() shows '\n' inside a cell (USD on top, THB below?)
                    print(f"  row {r}: {[mask(c) if c is not None else None for c in row]!r}")


if __name__ == "__main__":
    main()
