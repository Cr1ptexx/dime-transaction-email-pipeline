"""Email source for demo mode: read saved .eml files into RawEmail.

run_sweep takes any iterable of RawEmail, so a folder of .eml files and Gmail
are interchangeable sources (docs/design-concept.md section 16).

Nothing here logs or prints email content.
"""

from __future__ import annotations

from collections.abc import Iterator
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from enum import Enum
from pathlib import Path

from dime_transaction_email_pipeline.load_raw import RawEmail


class EmlFailure(str, Enum):
    MISSING_MESSAGE_ID = "missing_message_id"
    NO_PDF_ATTACHMENT = "no_pdf_attachment"
    MULTIPLE_PDF_ATTACHMENTS = "multiple_pdf_attachments"


class EmlError(Exception):
    """The .eml file cannot become a RawEmail. Carries the file name only, never content."""

    def __init__(self, reason: EmlFailure, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason.value}: {detail}" if detail else reason.value)


def _is_pdf(part) -> bool:
    if part.get_content_type() == "application/pdf":
        return True
    name = part.get_filename() or ""
    return part.is_attachment() and name.lower().endswith(".pdf")


def read_eml(data: bytes, *, source: str = "") -> RawEmail:
    """Turn the raw bytes of one .eml file into a RawEmail.

    - message_id: the Message-ID header without <>  (required)
    - thread_id:  a saved .eml has no Gmail thread id -> first id in References, else message_id
    - exactly one PDF attachment, otherwise EmlError (same rule as the Gmail path)
    """
    msg = BytesParser(policy=policy.default).parsebytes(data)

    message_id = (msg.get("Message-ID") or "").strip().strip("<>")
    if not message_id:
        raise EmlError(EmlFailure.MISSING_MESSAGE_ID, source)

    pdfs = [part for part in msg.walk() if not part.is_multipart() and _is_pdf(part)]
    if not pdfs:
        raise EmlError(EmlFailure.NO_PDF_ATTACHMENT, source)
    if len(pdfs) > 1:
        raise EmlError(EmlFailure.MULTIPLE_PDF_ATTACHMENTS, source)
    pdf = pdfs[0]

    references = (msg.get("References") or "").split()
    thread_id = references[0].strip("<>") if references else message_id

    received_at = None
    if msg.get("Date"):
        try:
            received_at = parsedate_to_datetime(str(msg["Date"]))
        except (TypeError, ValueError):
            received_at = None

    return RawEmail(
        message_id=message_id,
        thread_id=thread_id,
        received_at=received_at,
        sender=str(msg["From"]) if msg.get("From") else None,
        subject=str(msg["Subject"]) if msg.get("Subject") else None,
        attachment_filename=pdf.get_filename() or "attachment.pdf",
        attachment_bytes=pdf.get_payload(decode=True) or b"",
    )


def iter_eml_dir(folder: str | Path) -> Iterator[RawEmail]:
    """Yield a RawEmail for every *.eml in `folder`, in file-name order.

    Lazy (one file in memory at a time), like a real email source. A broken
    file raises EmlError and stops the sweep: the source itself is wrong.
    """
    for path in sorted(Path(folder).glob("*.eml")):
        yield read_eml(path.read_bytes(), source=path.name)
