"""Spec for docs/tasks/06-orchestrator.md: process_email (runs ONE email through every stage).

Needs the Postgres from docker-compose with migrations/001 AND 002 applied.
If the DB is not reachable, or the tables do not exist yet, every test here is
skipped, not failed.

process_email does NOT commit. Every test runs inside a transaction that is
rolled back afterwards, so nothing is left in dime.raw_emails / dime.transactions.

Real stages are used end to end: a synthetic encrypted PDF (tests/pdf_factory.py)
goes through decrypt -> parse -> validate -> load. Synthetic data only.
"""

from __future__ import annotations

import os
import re
from dataclasses import replace
from unittest import mock

import psycopg
import pytest
from dotenv import load_dotenv
from psycopg.rows import dict_row

from dime_transaction_email_pipeline.load_raw import RawEmail
from dime_transaction_email_pipeline.pipeline import ProcessOutcome, process_email
from tests.pdf_factory import FAKE_PASSWORD, FakeSummary, FakeTrade, make_dime_pdf

SELL = FakeTrade(
    order_id="100002", transaction_type="SEL", symbol="WIDG", exchange="XNYS",
    units="0.0012345", unit_price="12,345.67", gross_usd="15.24", fee_usd="0.02",
    wht_usd="0.00", total_usd="15.22", gross_thb="502.92", fee_thb="0.66",
    wht_thb="0.00", total_thb="502.26",
)
# Summary that matches (BUY, SEL): fee 5.28 + 0.66 = 5.94 = 5.55 + 0.39
BOTH_SUMMARY = FakeSummary(
    total_buy="4,955.28", total_sell="502.26", total_fee_ex_vat="5.55",
    discount="0.00", fee_after_discount="5.55", vat="0.39", wht="0.00",
)

# parse_error may hold only a reason code plus row=/field= locations, never real values.
SAFE_ERROR = re.compile(r"^[a-z_]+( (row|field)=\S+)*$")


# --- fixtures / helpers (setup — given) ------------------------------------

def _database_url() -> str | None:
    """Build the URL from POSTGRES_* only, so the tests don't need the PDF password."""
    load_dotenv()
    user = os.environ.get("POSTGRES_USER")
    password = os.environ.get("POSTGRES_PASSWORD")
    db = os.environ.get("POSTGRES_DB")
    if not (user and password and db):
        return None
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


@pytest.fixture
def conn():
    url = _database_url()
    if url is None:
        pytest.skip("POSTGRES_* not set (.env) — DB tests skipped")
    try:
        c = psycopg.connect(url, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("Postgres not reachable — run `docker compose up -d`")
    with c.cursor() as cur:
        cur.execute("SELECT to_regclass('dime.raw_emails'), to_regclass('dime.transactions')")
        raw, tx = cur.fetchone()
    if raw is None or tx is None:
        c.close()
        pytest.skip("dime tables missing — apply migrations/001 and 002")
    try:
        yield c
    finally:
        c.rollback()  # undo everything the test inserted
        c.close()


def make_email(pdf: bytes | None = None, **overrides) -> RawEmail:
    """A fake email carrying an encrypted synthetic PDF (default: one valid BUY)."""
    if pdf is None:
        pdf = make_dime_pdf(password=FAKE_PASSWORD)
    fields = dict(
        message_id="test-proc-001", thread_id="thread-001", received_at=None,
        sender="noreply@example.com", subject="fake subject",
        attachment_filename="fake.pdf", attachment_bytes=pdf,
    )
    fields.update(overrides)
    return RawEmail(**fields)


def raw_row(conn, message_id: str = "test-proc-001") -> dict | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM dime.raw_emails WHERE message_id = %s", (message_id,))
        return cur.fetchone()


def tx_rows(conn, message_id: str = "test-proc-001") -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT t.* FROM dime.transactions t JOIN dime.raw_emails r ON r.id = t.raw_email_id "
            "WHERE r.message_id = %s ORDER BY t.source_ref",
            (message_id,),
        )
        return cur.fetchall()


def count_raw(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM dime.raw_emails WHERE message_id LIKE 'test-proc-%'")
        return cur.fetchone()[0]


def count_tx(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM dime.transactions WHERE source_ref IN ('100001', '100002')")
        return cur.fetchone()[0]


def assert_failed(conn, outcome, code_prefix: str, message_id: str = "test-proc-001") -> dict:
    """Shared checks for every failure case: marked failed, error is a safe code, nothing loaded."""
    assert outcome is ProcessOutcome.FAILED
    row = raw_row(conn, message_id)
    assert row is not None, "the email must stay registered in raw_emails even when it fails"
    assert row["parse_status"] == "failed"
    assert row["parse_error"].startswith(code_prefix)
    assert SAFE_ERROR.match(row["parse_error"]), "parse_error must be a code only"
    assert row["parsed_at"] is not None
    assert tx_rows(conn, message_id) == []
    return row


# --- case 1: happy path ----------------------------------------------------

def test_valid_email_is_parsed_and_loaded(conn):
    outcome = process_email(conn, make_email(), FAKE_PASSWORD)

    assert outcome is ProcessOutcome.PARSED
    row = raw_row(conn)
    assert row["parse_status"] == "parsed"
    assert row["parse_error"] is None
    assert row["parsed_at"] is not None
    rows = tx_rows(conn)
    assert [r["source_ref"] for r in rows] == ["100001"]
    assert rows[0]["raw_email_id"] == row["id"]


def test_document_with_two_orders_loads_both(conn):
    pdf = make_dime_pdf(password=FAKE_PASSWORD, trades=(FakeTrade(), SELL), summary=BOTH_SUMMARY)

    outcome = process_email(conn, make_email(pdf), FAKE_PASSWORD)

    assert outcome is ProcessOutcome.PARSED
    assert [r["source_ref"] for r in tx_rows(conn)] == ["100001", "100002"]


def test_unencrypted_pdf_also_works(conn):
    outcome = process_email(conn, make_email(make_dime_pdf()), FAKE_PASSWORD)
    assert outcome is ProcessOutcome.PARSED


# --- case 2: a stage rejects the email -> failed + code, nothing loaded ----

def test_wrong_password_marks_failed(conn):
    outcome = process_email(conn, make_email(), "not-the-password")
    row = assert_failed(conn, outcome, "wrong_password")
    assert "not-the-password" not in row["parse_error"]


def test_not_a_pdf_marks_failed(conn):
    outcome = process_email(conn, make_email(b"this is not a pdf"), FAKE_PASSWORD)
    assert_failed(conn, outcome, "not_a_pdf")


def test_parse_failure_marks_failed_with_location(conn):
    pdf = make_dime_pdf(password=FAKE_PASSWORD, fx=None)  # no "THB/USD = ..." line
    outcome = process_email(conn, make_email(pdf), FAKE_PASSWORD)
    row = assert_failed(conn, outcome, "missing_fx")
    assert "field=tax_fx_rate" in row["parse_error"]


def test_validation_failure_marks_failed_with_location(conn):
    bad = replace(FakeTrade(), total_thb="9,999.99")  # row no longer adds up
    pdf = make_dime_pdf(password=FAKE_PASSWORD, trades=(bad,))
    outcome = process_email(conn, make_email(pdf), FAKE_PASSWORD)
    row = assert_failed(conn, outcome, "row_arithmetic_mismatch")
    assert "row=" in row["parse_error"]


def test_failed_email_does_not_hide_the_next_one(conn):
    process_email(conn, make_email(b"junk", message_id="test-proc-001"), FAKE_PASSWORD)
    outcome = process_email(conn, make_email(message_id="test-proc-002"), FAKE_PASSWORD)

    assert outcome is ProcessOutcome.PARSED
    assert raw_row(conn, "test-proc-001")["parse_status"] == "failed"
    assert raw_row(conn, "test-proc-002")["parse_status"] == "parsed"


# --- case 3: same email again ---------------------------------------------

def test_second_run_of_a_parsed_email_is_skipped(conn):
    email = make_email()
    process_email(conn, email, FAKE_PASSWORD)
    before = raw_row(conn)

    outcome = process_email(conn, email, FAKE_PASSWORD)

    assert outcome is ProcessOutcome.SKIPPED
    assert raw_row(conn) == before          # status, parsed_at, everything untouched
    assert len(tx_rows(conn)) == 1
    assert count_raw(conn) == 1


def test_failed_email_is_skipped_not_retried(conn):
    email = make_email()
    process_email(conn, email, "wrong")
    before = raw_row(conn)

    # even with the right password now: a failed email waits for a human reset
    outcome = process_email(conn, email, FAKE_PASSWORD)

    assert outcome is ProcessOutcome.SKIPPED
    assert raw_row(conn) == before
    assert tx_rows(conn) == []


def test_reset_to_pending_lets_a_failed_email_be_processed_again(conn):
    email = make_email()
    process_email(conn, email, "wrong")
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE dime.raw_emails SET parse_status = 'pending', parse_error = NULL, parsed_at = NULL "
            "WHERE message_id = %s", (email.message_id,))

    outcome = process_email(conn, email, FAKE_PASSWORD)

    assert outcome is ProcessOutcome.PARSED
    row = raw_row(conn)
    assert row["parse_status"] == "parsed"
    assert row["parse_error"] is None
    assert len(tx_rows(conn)) == 1


# --- case 4: same orders in a different email -------------------------------

def test_same_orders_in_another_email_is_possible_duplicate(conn):
    process_email(conn, make_email(message_id="test-proc-001"), FAKE_PASSWORD)

    outcome = process_email(conn, make_email(message_id="test-proc-002"), FAKE_PASSWORD)

    assert outcome is ProcessOutcome.POSSIBLE_DUPLICATE
    second = raw_row(conn, "test-proc-002")
    assert second["parse_status"] == "possible_duplicate"
    assert second["parse_error"] is None
    assert second["parsed_at"] is not None
    assert tx_rows(conn, "test-proc-002") == []
    assert len(tx_rows(conn, "test-proc-001")) == 1     # original rows untouched
    assert count_tx(conn) == 1


# --- case 5: transaction boundary -------------------------------------------

def test_process_email_does_not_commit(conn):
    process_email(conn, make_email(), FAKE_PASSWORD)

    other = psycopg.connect(_database_url(), connect_timeout=3)
    try:
        with other.cursor() as cur:
            cur.execute("SELECT count(*) FROM dime.raw_emails WHERE message_id = 'test-proc-001'")
            assert cur.fetchone()[0] == 0, "another connection must not see uncommitted rows"
    finally:
        other.close()


def test_failed_email_is_not_committed_either(conn):
    process_email(conn, make_email(b"junk"), FAKE_PASSWORD)

    other = psycopg.connect(_database_url(), connect_timeout=3)
    try:
        with other.cursor() as cur:
            cur.execute("SELECT count(*) FROM dime.raw_emails WHERE message_id = 'test-proc-001'")
            assert cur.fetchone()[0] == 0
    finally:
        other.close()


def test_db_error_while_loading_propagates_and_rollback_leaves_nothing(conn):
    boom = psycopg.errors.CheckViolation("simulated DB rejection")
    with mock.patch(
        "dime_transaction_email_pipeline.pipeline.load_transactions", side_effect=boom,
    ):
        with pytest.raises(psycopg.errors.CheckViolation):
            process_email(conn, make_email(), FAKE_PASSWORD)

    conn.rollback()  # what the caller (run_sweep) does on an exception
    assert raw_row(conn) is None
    assert count_tx(conn) == 0


# --- case 6: nothing sensitive leaks ---------------------------------------

def test_parse_error_never_contains_values_from_the_document(conn):
    bad = replace(FakeTrade(), total_thb="9,999.99")
    pdf = make_dime_pdf(password=FAKE_PASSWORD, trades=(bad,))
    process_email(conn, make_email(pdf), FAKE_PASSWORD)

    error = raw_row(conn)["parse_error"]
    for secret in (FAKE_PASSWORD, "9,999.99", "9999.99", "ACME", "100001"):
        assert secret not in error
