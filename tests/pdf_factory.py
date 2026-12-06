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
