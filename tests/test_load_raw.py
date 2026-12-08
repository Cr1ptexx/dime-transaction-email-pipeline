"""Tests for load_raw.insert_raw_email (step 2: raw_emails).

Needs the Postgres from docker-compose with migrations/001 applied.
If the DB is not reachable (e.g. in CI without a Postgres service) every test
here is skipped, not failed.

Every test runs inside a transaction that is rolled back afterwards,
so nothing is left in dime.raw_emails.
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone

import psycopg
import pytest
from psycopg.rows import dict_row
from dotenv import load_dotenv

from dime_transaction_email_pipeline.load_raw import RawEmail, insert_raw_email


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
    try:
        yield c
    finally:
        c.rollback()  # undo everything the test inserted
        c.close()


def make_email(**overrides) -> RawEmail:
    """A fake email. Change any field with keyword args, e.g. make_email(subject="x")."""
    fields = dict(
        message_id="test-001",
        thread_id="thread-001",
        received_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
        sender="noreply@example.com",
        subject="fake subject",
        attachment_filename="fake.pdf",
        attachment_bytes=b"fake-pdf-bytes",
    )
    fields.update(overrides)
    return RawEmail(**fields)


def fetch_row(conn, message_id: str) -> dict | None:
    """Read one row back from dime.raw_emails as a dict (None if missing)."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM dime.raw_emails WHERE message_id = %s", (message_id,))
        return cur.fetchone()


def count_rows(conn, message_id: str) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM dime.raw_emails WHERE message_id = %s", (message_id,))
        return cur.fetchone()[0]


# --- case 1: new email (example — complete) ---------------------------------

def test_new_email_returns_true_and_is_pending(conn):
    # 1. arrange
    email = make_email()

    # 2. act
    result = insert_raw_email(conn, email)

    # 3. assert
    assert result is True
    row = fetch_row(conn, "test-001")
    assert row is not None
    assert row["parse_status"] == "pending"
    assert row["parse_error"] is None
    assert row["parsed_at"] is None



def test_duplicate_message_id_returns_false_and_keeps_first_row(conn): 
    #check that if the second insertion of the same email type got replaced in the db
    insert_raw_email(conn, make_email())
    result = insert_raw_email(conn, make_email(subject="second"))
    assert result is False
    assert count_rows(conn, "test-001") == 1
    row = fetch_row(conn, "test-001")
    assert row["subject"] == "fake subject"


def test_sha256_and_size_match_the_attachment(conn):
    #check that if the sha256 generators decrypt the bytes correctly
    data = b"a fake dpf"
    insert_raw_email(conn, make_email(attachment_bytes = data))
    row = fetch_row(conn, "test-001")
    assert row["attachment_sha256"] == hashlib.sha256(data).hexdigest()
    assert row["attachment_size"] == len(data)

def test_table_has_no_bytea_column(conn):
    #checking that there is no column that contains a bytea type variable
    with conn.cursor() as cur:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'dime' AND table_name = 'raw_emails' AND data_type = 'bytea'")
        rows = cur.fetchall()
    assert rows == []

def test_empty_attachment_is_rejected(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_raw_email(conn , make_email(attachment_bytes = b""))
