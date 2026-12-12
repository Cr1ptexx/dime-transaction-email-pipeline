"""Tests for demo mode: the .eml reader and the committed demo emails.

Part 1 needs no database: read_eml rules + each demo email through
decrypt -> parse -> validate gives the outcome its file name promises.

Part 2 runs the whole set through run_sweep on Postgres (skipped without a DB).
It COMMITS, like scripts/run_demo.py, so it deletes every 'demo-%' row before
and after each test -- running pytest also resets an earlier manual demo run.
"""

from __future__ import annotations

import os
from email.message import EmailMessage
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv

from dime_transaction_email_pipeline.decrypt import DecryptError, decrypt_pdf
from dime_transaction_email_pipeline.eml_source import EmlError, EmlFailure, iter_eml_dir, read_eml
from dime_transaction_email_pipeline.parse import parse_confirmation
from dime_transaction_email_pipeline.pipeline import SweepSummary, run_sweep
from dime_transaction_email_pipeline.validate import ValidationError, validate_confirmation
from tests.pdf_factory import FAKE_PASSWORD, make_pdf

DEMO_DIR = Path(__file__).parent / "fixtures" / "demo"
PREFIX = "demo-"

EXPECTED = {
    "demo-01-buy@example.invalid": ("parsed", None, 1),
    "demo-02-sell@example.invalid": ("parsed", None, 1),
    "demo-03-wrong-password@example.invalid": ("failed", "wrong_password", 0),
    "demo-04-bad-arithmetic@example.invalid": ("failed", "row_arithmetic_mismatch row=1 field=total_thb", 0),
    "demo-05-duplicate-order@example.invalid": ("possible_duplicate", None, 0),
}


def _eml(*, message_id: str | None = "<x@example.invalid>", pdfs: int = 1, references: str | None = None) -> bytes:
    msg = EmailMessage()
    if message_id:
        msg["Message-ID"] = message_id
    if references:
        msg["References"] = references
    msg["From"] = "Example Broker <no-reply@example.invalid>"
    msg["Subject"] = "[SYNTHETIC] test"
    msg["Date"] = "Thu, 15 Jan 2026 09:00:00 +0000"
    msg.set_content("synthetic")
    for i in range(pdfs):
        msg.add_attachment(make_pdf(), maintype="application", subtype="pdf", filename=f"s{i}.pdf")
    return msg.as_bytes()


# --- part 1: read_eml (no DB) ----------------------------------------------

def test_read_eml_fields():
    email = read_eml(_eml())
    assert email.message_id == "x@example.invalid", "angle brackets stripped"
    assert email.thread_id == email.message_id, "no References -> thread is the email itself"
    assert email.attachment_filename == "s0.pdf"
    assert email.attachment_bytes.startswith(b"%PDF")
    assert email.received_at is not None and email.received_at.tzinfo is not None
    assert email.subject == "[SYNTHETIC] test"


def test_thread_id_comes_from_references():
    email = read_eml(_eml(references="<root@example.invalid> <mid@example.invalid>"))
    assert email.thread_id == "root@example.invalid"


@pytest.mark.parametrize("kwargs, reason", [
    ({"message_id": None}, EmlFailure.MISSING_MESSAGE_ID),
    ({"pdfs": 0}, EmlFailure.NO_PDF_ATTACHMENT),
    ({"pdfs": 2}, EmlFailure.MULTIPLE_PDF_ATTACHMENTS),
])
def test_read_eml_rejects(kwargs, reason):
    with pytest.raises(EmlError) as exc:
        read_eml(_eml(**kwargs), source="bad.eml")
    assert exc.value.reason is reason
    assert exc.value.detail == "bad.eml", "error names the file, nothing from inside it"


def test_demo_folder_has_the_expected_emails_in_order():
    ids = [e.message_id for e in iter_eml_dir(DEMO_DIR)]
    assert ids == list(EXPECTED), "file-name order: 01-buy must load before 05-duplicate-order"


@pytest.mark.parametrize("email", list(iter_eml_dir(DEMO_DIR)), ids=lambda e: e.message_id.split("@")[0])
def test_each_demo_email_gives_its_promised_stage_result(email):
    status, error, _ = EXPECTED[email.message_id]
    try:
        validate_confirmation(parse_confirmation(decrypt_pdf(email.attachment_bytes, FAKE_PASSWORD)))
    except (DecryptError, ValidationError) as e:
        got = f"{e.reason.value} {e.detail}".strip()
        assert status == "failed" and got == error
    else:
        # parsed and possible_duplicate both pass every stage; the duplicate is found at load time
        assert status in ("parsed", "possible_duplicate")


# --- part 2: whole demo through run_sweep (Postgres) -------------------------

def _database_url() -> str | None:
    load_dotenv()
    user, password, db = (os.environ.get(n) for n in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"))
    if not (user and password and db):
        return None
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


def _cleanup(url: str) -> None:
    with psycopg.connect(url, connect_timeout=3) as c, c.cursor() as cur:
        cur.execute("SET lock_timeout = '5s'")
        cur.execute(
            "DELETE FROM dime.transactions WHERE raw_email_id IN "
            "(SELECT id FROM dime.raw_emails WHERE message_id LIKE %s)", (PREFIX + "%",))
        cur.execute("DELETE FROM dime.raw_emails WHERE message_id LIKE %s", (PREFIX + "%",))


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
        if not all(cur.fetchone()):
            c.close()
            pytest.skip("dime tables missing — apply migrations/001 and 002")
    c.rollback()
    _cleanup(url)
    yield c
    c.rollback()
    c.close()
    _cleanup(url)


def _rows(conn) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT r.message_id, r.parse_status, r.parse_error, count(t.id)
               FROM dime.raw_emails r LEFT JOIN dime.transactions t ON t.raw_email_id = r.id
               WHERE r.message_id LIKE %s GROUP BY r.id""", (PREFIX + "%",))
        return {m: (s, e, n) for m, s, e, n in cur.fetchall()}


def test_demo_run_end_to_end(conn):
    summary = run_sweep(conn, iter_eml_dir(DEMO_DIR), FAKE_PASSWORD)

    assert summary == SweepSummary(parsed=2, failed=2, possible_duplicate=1, skipped=0, errors=0)
    assert _rows(conn) == EXPECTED


def test_demo_run_again_is_idempotent(conn):
    run_sweep(conn, iter_eml_dir(DEMO_DIR), FAKE_PASSWORD)
    again = run_sweep(conn, iter_eml_dir(DEMO_DIR), FAKE_PASSWORD)

    assert again == SweepSummary(skipped=5)
    assert _rows(conn) == EXPECTED, "second run changes nothing"
