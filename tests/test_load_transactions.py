"""Spec for docs/tasks/05-load.md: load_transactions (step: Load + duplicate check).

Needs the Postgres from docker-compose with migrations/001 AND 002 applied.
If the DB is not reachable, or dime.transactions does not exist yet, every test
here is skipped, not failed.

Every test runs inside a transaction that is rolled back afterwards, so nothing
is left in dime.raw_emails / dime.transactions.

Synthetic data only (ACME / WIDG, FX 33.0000) — no values from real statements.
"""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import psycopg
import pytest
from dotenv import load_dotenv
from psycopg.rows import dict_row

from dime_transaction_email_pipeline.load_raw import RawEmail, insert_raw_email
from dime_transaction_email_pipeline.load_transactions import LoadOutcome, load_transactions
from dime_transaction_email_pipeline.parse import ParsedConfirmation, ParsedSummary, ParsedTrade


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


def _connect():
    url = _database_url()
    if url is None:
        pytest.skip("POSTGRES_* not set (.env) — DB tests skipped")
    try:
        return psycopg.connect(url, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("Postgres not reachable — run `docker compose up -d`")


@pytest.fixture
def conn():
    c = _connect()
    with c.cursor() as cur:
        cur.execute("SELECT to_regclass('dime.transactions')")
        exists = cur.fetchone()[0] is not None
    if not exists:
        c.close()
        pytest.skip("dime.transactions missing — apply migrations/002_create_transactions.sql")
    try:
        yield c
    finally:
        c.rollback()  # undo everything the test inserted
        c.close()


# Every row is internally consistent at FX 33.0000 (same numbers as test_validate.py).
BUY = ParsedTrade(
    order_id="100001", settlement_date=date(2026, 1, 15), transaction_type="BUY",
    symbol="ACME", exchange="XNAS", units=D("1.5000000"), unit_price=D("100.00"), currency="USD",
    gross_usd=D("150.00"), fee_usd=D("0.16"), wht_usd=D("0.00"), total_usd=D("150.16"),
    gross_thb=D("4950.00"), fee_thb=D("5.28"), wht_thb=D("0.00"), total_thb=D("4955.28"),
)
SEL = ParsedTrade(
    order_id="100002", settlement_date=date(2026, 1, 15), transaction_type="SEL",
    symbol="WIDG", exchange="XNYS", units=D("0.0012345"), unit_price=D("12345.67"), currency="USD",
    gross_usd=D("15.24"), fee_usd=D("0.02"), wht_usd=D("0.00"), total_usd=D("15.22"),
    gross_thb=D("502.92"), fee_thb=D("0.66"), wht_thb=D("0.00"), total_thb=D("502.26"),
)
# load_transactions does not store the summary, so its values don't matter here.
ANY_SUMMARY = ParsedSummary(
    total_buy=D("0"), total_sell=D("0"), total_fee_ex_vat=D("0"), discount=D("0"),
    fee_after_discount=D("0"), vat=D("0"), wht=D("0"),
)
FX_RATE = D("33.0000")
FX_DATE = date(2026, 1, 14)

MONEY_FIELDS = (
    "units", "unit_price",
    "gross_usd", "fee_usd", "wht_usd", "total_usd",
    "gross_thb", "fee_thb", "wht_thb", "total_thb",
)


def make_doc(*trades: ParsedTrade, fx_rate=FX_RATE, fx_date=FX_DATE) -> ParsedConfirmation:
    """A parsed confirmation holding `trades` (default: BUY then SEL)."""
    return ParsedConfirmation(
        trades=trades or (BUY, SEL),
        summary=ANY_SUMMARY,
        tax_fx_rate=fx_rate,
        tax_fx_date=fx_date,
    )


def new_raw_email(conn, message_id: str = "test-load-001") -> int:
    """Insert a fake email into dime.raw_emails (with the real step-2 function) and return its id."""
    insert_raw_email(conn, RawEmail(
        message_id=message_id, thread_id="thread-001", received_at=None,
        sender="noreply@example.com", subject="fake subject",
        attachment_filename="fake.pdf", attachment_bytes=b"fake-pdf-bytes",
    ))
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM dime.raw_emails WHERE message_id = %s", (message_id,))
        return cur.fetchone()[0]


def fetch_tx(conn, source_ref: str) -> dict | None:
    """Read one row back from dime.transactions as a dict (None if missing)."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM dime.transactions WHERE source_ref = %s", (source_ref,))
        return cur.fetchone()


def count_tx(conn, raw_email_id: int | None = None) -> int:
    with conn.cursor() as cur:
        if raw_email_id is None:
            cur.execute("SELECT count(*) FROM dime.transactions WHERE source_ref IN ('100001', '100002')")
        else:
            cur.execute("SELECT count(*) FROM dime.transactions WHERE raw_email_id = %s", (raw_email_id,))
        return cur.fetchone()[0]


# --- case 1: new document ----------------------------------------------------

def test_new_document_inserts_every_row_and_returns_inserted(conn):
    # 1. arrange
    email_id = new_raw_email(conn)

    # 2. act
    result = load_transactions(conn, email_id, make_doc(BUY, SEL))

    # 3. assert
    assert result is LoadOutcome.INSERTED
    assert count_tx(conn, email_id) == 2
    assert fetch_tx(conn, "100001") is not None
    assert fetch_tx(conn, "100002") is not None


def test_source_ref_is_the_order_id_and_rows_link_back_to_the_email(conn):
    email_id = new_raw_email(conn)
    load_transactions(conn, email_id, make_doc(BUY))
    row = fetch_tx(conn, "100001")
    assert row["source_ref"] == "100001"
    assert row["raw_email_id"] == email_id


def test_every_value_is_stored_exactly_as_parsed(conn):
    email_id = new_raw_email(conn)
    load_transactions(conn, email_id, make_doc(BUY, SEL))
    for trade in (BUY, SEL):
        row = fetch_tx(conn, trade.order_id)
        assert row["settlement_date"] == trade.settlement_date
        assert row["transaction_type"] == trade.transaction_type
        assert row["symbol"] == trade.symbol
        assert row["exchange"] == trade.exchange
        assert row["currency"] == trade.currency
        for name in MONEY_FIELDS:
            assert isinstance(row[name], D), f"{name} must come back as Decimal (NUMERIC), not float"
            assert row[name] == getattr(trade, name), name


def test_no_digits_are_lost_for_long_decimals(conn):
    # NUMERIC(p, 2) would silently round 12.3456 -> 12.35 on insert.
    trade = replace(BUY, units=D("0.1234567"), unit_price=D("12.3456"))
    email_id = new_raw_email(conn)
    load_transactions(conn, email_id, make_doc(trade))
    row = fetch_tx(conn, "100001")
    assert row["units"] == D("0.1234567")
    assert row["unit_price"] == D("12.3456")


def test_tax_fx_is_copied_to_every_row(conn):
    email_id = new_raw_email(conn)
    load_transactions(conn, email_id, make_doc(BUY, SEL))
    for order_id in ("100001", "100002"):
        row = fetch_tx(conn, order_id)
        assert row["tax_fx_rate"] == FX_RATE
        assert row["tax_fx_date"] == FX_DATE


def test_loaded_at_is_filled(conn):
    email_id = new_raw_email(conn)
    load_transactions(conn, email_id, make_doc(BUY))
    assert fetch_tx(conn, "100001")["loaded_at"] is not None


# --- case 2: same email again (re-run) ---------------------------------------

def test_running_twice_returns_already_loaded_and_adds_nothing(conn):
    email_id = new_raw_email(conn)
    load_transactions(conn, email_id, make_doc(BUY, SEL))

    result = load_transactions(conn, email_id, make_doc(BUY, SEL))

    assert result is LoadOutcome.ALREADY_LOADED
    assert count_tx(conn, email_id) == 2


def test_rerun_with_some_rows_missing_inserts_only_the_missing_ones(conn):
    # Cannot happen with 1 DB transaction per email, but the result must still be correct.
    email_id = new_raw_email(conn)
    load_transactions(conn, email_id, make_doc(BUY))

    result = load_transactions(conn, email_id, make_doc(BUY, SEL))

    assert result is LoadOutcome.INSERTED
    assert count_tx(conn, email_id) == 2


# --- case 3: same order from ANOTHER email -----------------------------------

def test_same_order_from_another_email_is_possible_duplicate(conn):
    first = new_raw_email(conn, "test-load-001")
    second = new_raw_email(conn, "test-load-002")
    load_transactions(conn, first, make_doc(BUY))

    result = load_transactions(conn, second, make_doc(BUY))

    assert result is LoadOutcome.POSSIBLE_DUPLICATE
    assert count_tx(conn, second) == 0
    assert fetch_tx(conn, "100001")["raw_email_id"] == first  # first row untouched


def test_possible_duplicate_inserts_nothing_from_that_document(conn):
    # SEL is new, BUY clashes with another email -> the whole document waits for the owner.
    first = new_raw_email(conn, "test-load-001")
    second = new_raw_email(conn, "test-load-002")
    load_transactions(conn, first, make_doc(BUY))

    result = load_transactions(conn, second, make_doc(BUY, SEL))

    assert result is LoadOutcome.POSSIBLE_DUPLICATE
    assert fetch_tx(conn, "100002") is None
    assert count_tx(conn) == 1


# --- responsibilities that are NOT load's -----------------------------------

def test_does_not_change_the_raw_email_status(conn):
    # Setting parse_status is the orchestrator's job (task 06).
    email_id = new_raw_email(conn)
    load_transactions(conn, email_id, make_doc(BUY))
    with conn.cursor() as cur:
        cur.execute("SELECT parse_status FROM dime.raw_emails WHERE id = %s", (email_id,))
        assert cur.fetchone()[0] == "pending"


def test_does_not_commit(conn):
    # The orchestrator commits once per email; another connection must not see the rows yet.
    email_id = new_raw_email(conn)
    load_transactions(conn, email_id, make_doc(BUY))
    other = _connect()
    try:
        with other.cursor() as cur:
            cur.execute("SELECT count(*) FROM dime.transactions WHERE raw_email_id = %s", (email_id,))
            assert cur.fetchone()[0] == 0
    finally:
        other.close()


# --- the table itself guards the contract (migration 002) --------------------

def test_unknown_raw_email_id_is_rejected(conn):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        load_transactions(conn, -1, make_doc(BUY))


def test_unverified_type_is_rejected_by_the_table(conn):
    email_id = new_raw_email(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        load_transactions(conn, email_id, make_doc(replace(BUY, transaction_type="REW")))


def test_non_positive_units_are_rejected_by_the_table(conn):
    email_id = new_raw_email(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        load_transactions(conn, email_id, make_doc(replace(BUY, units=D("0"))))


def test_missing_tax_fx_is_rejected_by_the_table(conn):
    email_id = new_raw_email(conn)
    with pytest.raises(psycopg.errors.NotNullViolation):
        load_transactions(conn, email_id, make_doc(BUY, fx_rate=None, fx_date=None))


def test_no_float_columns(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'dime' AND table_name = 'transactions' "
            "AND data_type IN ('real', 'double precision', 'money')"
        )
        assert cur.fetchall() == []
