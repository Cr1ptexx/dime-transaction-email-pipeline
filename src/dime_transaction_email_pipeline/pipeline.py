"""Orchestrator: runs ONE email through every stage (task: docs/tasks/06-orchestrator.md).

process_email does NOT commit or roll back. The caller does: run_sweep in real use,
the test fixture (rollback) in tests.
"""

from __future__ import annotations

from enum import Enum

from dime_transaction_email_pipeline.decrypt import DecryptError, decrypt_pdf
from dime_transaction_email_pipeline.load_raw import RawEmail, insert_raw_email
from dime_transaction_email_pipeline.load_transactions import LoadOutcome, load_transactions
from dime_transaction_email_pipeline.parse import ParseError, parse_confirmation
from dime_transaction_email_pipeline.validate import ValidationError, validate_confirmation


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