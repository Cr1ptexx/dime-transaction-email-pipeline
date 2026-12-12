"""Orchestrator: process_email runs ONE email through every stage; run_sweep loops over emails.

process_email does NOT commit or roll back. The caller does: run_sweep in real use,
the test fixture (rollback) in tests.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum

from dime_transaction_email_pipeline.decrypt import DecryptError, decrypt_pdf
from dime_transaction_email_pipeline.load_raw import RawEmail, insert_raw_email
from dime_transaction_email_pipeline.load_transactions import LoadOutcome, load_transactions
from dime_transaction_email_pipeline.parse import ParseError, parse_confirmation
from dime_transaction_email_pipeline.validate import ValidationError, validate_confirmation

logger = logging.getLogger(__name__)


class ProcessOutcome(str, Enum):
    PARSED = "parsed"
    FAILED = "failed"
    POSSIBLE_DUPLICATE = "possible_duplicate"
    SKIPPED = "skipped"      # not 'pending' any more: nothing was done


def _mark(conn, raw_email_id: int, status: str, error: str | None) -> None:
    sql = """UPDATE dime.raw_emails
            SET parse_status = %s,
                parse_error = %s,
                parsed_at = now()
            WHERE id = %s
          """
    with conn.cursor() as cur:
        cur.execute(sql, (status, error, raw_email_id))
            


def process_email(conn, email: RawEmail, password: str) -> ProcessOutcome:
    insert_raw_email(conn, email)
    sql = """SELECT id, parse_status FROM dime.raw_emails WHERE message_id = %s FOR UPDATE"""
    with conn.cursor() as cur:
        cur.execute(sql, (email.message_id,))
        raw_email_id , status = cur.fetchone()
        if status != "pending":
            return ProcessOutcome.SKIPPED

    try:
        pdf = decrypt_pdf(email.attachment_bytes, password)
        parsed = parse_confirmation(pdf)
        validate_confirmation(parsed)
    except (DecryptError, ParseError, ValidationError) as e:
        code = e.reason.value
        if e.detail:
            code = f"{code} {e.detail}"
        _mark(conn, raw_email_id, "failed", code)
        return ProcessOutcome.FAILED
    outcome = load_transactions(conn, raw_email_id, parsed)
    if outcome == LoadOutcome.POSSIBLE_DUPLICATE:
        _mark(conn, raw_email_id, "possible_duplicate", None)
        return ProcessOutcome.POSSIBLE_DUPLICATE
    _mark(conn, raw_email_id, "parsed",None)
    return ProcessOutcome.PARSED


# ---------------------------------------------------------------------------
# run_sweep: one DB transaction per email (docs/design-concept.md section 13)
# ---------------------------------------------------------------------------


@dataclass
class SweepSummary:
    parsed: int = 0
    failed: int = 0
    possible_duplicate: int = 0
    skipped: int = 0
    errors: int = 0        # exception process_email did not catch -> rolled back, nothing left in DB


def run_sweep(conn, emails: Iterable[RawEmail], password: str) -> SweepSummary:
    """Run every email through process_email: 1 DB transaction per email.

    Does not open or close conn. Commits after EACH email (FAILED included).
    """
    summary = SweepSummary()

    for email in emails:
        try:
            outcome = process_email(conn, email, password)
            conn.commit()
        except Exception as e:
            conn.rollback()
            summary.errors += 1
            logger.error("%s -> error %s", email.message_id, type(e).__name__)
        else:
            if outcome == ProcessOutcome.PARSED:
                summary.parsed += 1
            elif outcome == ProcessOutcome.FAILED:
                summary.failed += 1
            elif outcome == ProcessOutcome.POSSIBLE_DUPLICATE:
                summary.possible_duplicate +=1
            elif outcome == ProcessOutcome.SKIPPED:
                summary.skipped += 1
            logger.info("%s -> %s", email.message_id, outcome.value)

    return summary
