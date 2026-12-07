from __future__ import annotations

from enum import Enum
import pikepdf
import io

class DecryptFailure(str, Enum):
    """Reason codes stored with parse_status = 'failed'."""

    WRONG_PASSWORD = "wrong_password"
    NOT_A_PDF = "not_a_pdf"          # empty bytes, random bytes, truncated/corrupt file
    MISSING_PASSWORD = "missing_password"  # PDF is encrypted but password is empty


class DecryptError(Exception):
    """Raised when a PDF cannot be decrypted. Never contains the password."""

    def __init__(self, reason: DecryptFailure, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason.value}: {detail}" if detail else reason.value)


def decrypt_pdf(data: bytes, password: str) -> bytes:
    """Return the PDF as unencrypted bytes. Never writes to disk.

    - encrypted + correct password  -> unencrypted PDF bytes
    - not encrypted                 -> valid PDF bytes (pass through)
    - encrypted + wrong password    -> DecryptError(WRONG_PASSWORD)
    - encrypted + empty password    -> DecryptError(MISSING_PASSWORD)
    - not a readable PDF            -> DecryptError(NOT_A_PDF)
    """
    newData = io.BytesIO(data)
    try:
        with pikepdf.open(newData , password = password) as pdf:
            val = io.BytesIO()
            pdf.save(val)
            return val.getvalue()
    except pikepdf.PasswordError as e:
        if not password:
            raise DecryptError(DecryptFailure.MISSING_PASSWORD) from e
        else:
            raise DecryptError(DecryptFailure.WRONG_PASSWORD) from e
    except pikepdf.PdfError as e:
        raise DecryptError(DecryptFailure.NOT_A_PDF) from e

