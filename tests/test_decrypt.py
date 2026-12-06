"""Spec for step 1 (decrypt). Make these pass — don't edit them to pass.
Add your own cases at the bottom."""

from __future__ import annotations

import io
import os

import pdfplumber
import pikepdf
import pytest

from dime_transaction_email_pipeline.decrypt import DecryptError, DecryptFailure, decrypt_pdf
from tests.pdf_factory import FAKE_PASSWORD, make_pdf


def _text(pdf_bytes: bytes) -> str:
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return "".join(page.extract_text() or "" for page in pdf.pages)


# --- happy path -----------------------------------------------------------

def test_correct_password_returns_unencrypted_pdf():
    encrypted = make_pdf("TRADE BUY AAPL", password=FAKE_PASSWORD)

    out = decrypt_pdf(encrypted, FAKE_PASSWORD)

    assert isinstance(out, bytes)
    with pikepdf.open(io.BytesIO(out)) as pdf:  # opens with NO password
        assert not pdf.is_encrypted
    assert "TRADE BUY AAPL" in _text(out)


def test_unencrypted_pdf_passes_through():
    plain = make_pdf("PLAIN STATEMENT")

    out = decrypt_pdf(plain, FAKE_PASSWORD)

    assert "PLAIN STATEMENT" in _text(out)


def test_unencrypted_pdf_with_empty_password_is_fine():
    plain = make_pdf("NO PASSWORD NEEDED")

    assert "NO PASSWORD NEEDED" in _text(decrypt_pdf(plain, ""))


# --- failures: must raise, never skip silently ------------------------------

def test_wrong_password():
    encrypted = make_pdf(password=FAKE_PASSWORD)

    with pytest.raises(DecryptError) as exc:
        decrypt_pdf(encrypted, "wrong-password")

    assert exc.value.reason is DecryptFailure.WRONG_PASSWORD


def test_empty_password_on_encrypted_pdf():
    encrypted = make_pdf(password=FAKE_PASSWORD)

    with pytest.raises(DecryptError) as exc:
        decrypt_pdf(encrypted, "")

    assert exc.value.reason is DecryptFailure.MISSING_PASSWORD


@pytest.mark.parametrize(
    "data",
    [b"", b"hello, not a pdf", b"%PDF-1.7\n garbage garbage", None],
    ids=["empty", "text", "fake-header", "truncated"],
)
def test_not_a_pdf(data):
    if data is None:  # only the first 64 bytes of a real encrypted PDF (unrecoverable)
        data = make_pdf(password=FAKE_PASSWORD)[:64]

    with pytest.raises(DecryptError) as exc:
        decrypt_pdf(data, FAKE_PASSWORD)

    assert exc.value.reason is DecryptFailure.NOT_A_PDF


# --- security rules -------------------------------------------------------

def test_error_message_never_contains_password():
    encrypted = make_pdf(password=FAKE_PASSWORD)
    secret_attempt = "my-real-secret-999"

    with pytest.raises(DecryptError) as exc:
        decrypt_pdf(encrypted, secret_attempt)

    assert secret_attempt not in str(exc.value)
    assert secret_attempt not in repr(exc.value)


def test_writes_nothing_to_disk(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    decrypt_pdf(make_pdf(password=FAKE_PASSWORD), FAKE_PASSWORD)

    assert os.listdir(tmp_path) == []


# --- your own cases below ---------------------------------------------------
