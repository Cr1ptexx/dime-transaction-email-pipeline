"""Spec for docs/tasks/07-run-sweep.md: run_sweep (loops emails, ONE DB transaction per email).

Needs the Postgres from docker-compose with migrations/001 AND 002 applied.
If the DB is not reachable, or the tables do not exist yet, every test here is
skipped, not failed.

Unlike process_email, run_sweep COMMITS. So these tests cannot simply roll back:
every row they create uses message_id 'test-sweep-%' and is deleted before and
after each test (see the `conn` fixture). Order ids 3000xx are used so nothing
here can collide with rows from other test files.

Real stages are used end to end (synthetic encrypted PDFs from tests/pdf_factory.py).
Mocks are used only to simulate a DB error, a lost connection and Ctrl+C.
"""

from __future__ import annotations

import logging
import os
from unittest import mock

import psycopg
import pytest
from dotenv import load_dotenv

from dime_transaction_email_pipeline import pipeline
from dime_transaction_email_pipeline.load_raw import RawEmail
from dime_transaction_email_pipeline.pipeline import SweepSummary, run_sweep
from tests.pdf_factory import FAKE_PASSWORD, FakeTrade, make_dime_pdf

PREFIX = "test-sweep-"
# Only our own log lines are checked. NOTE: at DEBUG level pdfminer (used by pdfplumber)
# logs the PDF's text itself — never turn on DEBUG for third-party loggers on real PDFs.
OUR_LOGGERS = "dime_transaction_email_pipeline"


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


def _cleanup(url: str) -> None:
    """Delete every row these tests may have committed."""
    with psycopg.connect(url, connect_timeout=3) as c, c.cursor() as cur:
        cur.execute("SET lock_timeout = '5s'")
        cur.execute(
            "DELETE FROM dime.transactions WHERE raw_email_id IN "
            "(SELECT id FROM dime.raw_emails WHERE message_id LIKE %s)", (PREFIX + "%",))
        cur.execute("DELETE FROM dime.raw_emails WHERE message_id LIKE %s", (PREFIX + "%",))
    # `with psycopg.connect(...)` commits on a clean exit


@pytest.fixture
def db_url():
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
    c.close()
    if raw is None or tx is None:
        pytest.skip("dime tables missing — apply migrations/001 and 002")
    _cleanup(url)
    yield url
    _cleanup(url)


@pytest.fixture
def conn(db_url):
    c = psycopg.connect(db_url, connect_timeout=3)
    try:
        yield c
    finally:
        if not c.closed:
            c.rollback()  # release locks a buggy run_sweep might leave behind
            c.close()


def email(name: str, order_id: str = "300001", pdf: bytes | None = None) -> RawEmail:
    """A fake email; message_id = 'test-sweep-<name>'. Default PDF: one valid BUY."""
    if pdf is None:
        pdf = make_dime_pdf(password=FAKE_PASSWORD, trades=(FakeTrade(order_id=order_id),))
    return RawEmail(
        message_id=PREFIX + name, thread_id="thread-sweep", received_at=None,
        sender="noreply@example.com", subject="fake subject",
        attachment_filename="fake.pdf", attachment_bytes=pdf,
    )


def committed_statuses(url: str) -> dict[str, tuple[str, str | None]]:
    """What ANOTHER connection sees: {name: (parse_status, parse_error)} — committed rows only."""
    with psycopg.connect(url, connect_timeout=3) as other, other.cursor() as cur:
        cur.execute(
            "SELECT message_id, parse_status, parse_error FROM dime.raw_emails "
            "WHERE message_id LIKE %s", (PREFIX + "%",))
        return {mid[len(PREFIX):]: (status, err) for mid, status, err in cur.fetchall()}


def committed_orders(url: str) -> list[str]:
    with psycopg.connect(url, connect_timeout=3) as other, other.cursor() as cur:
        cur.execute(
            "SELECT t.source_ref FROM dime.transactions t "
            "JOIN dime.raw_emails r ON r.id = t.raw_email_id "
            "WHERE r.message_id LIKE %s ORDER BY t.source_ref", (PREFIX + "%",))
        return [r[0] for r in cur.fetchall()]


def mixed_batch() -> list[RawEmail]:
    return [
        email("a", "300001"),                    # parsed
        email("junk", pdf=b"not a pdf"),         # failed (not_a_pdf)
        email("dup", "300001"),                  # possible_duplicate (order already loaded by "a")
        email("c", "300002"),                    # parsed
    ]


# --- case 1: counting --------------------------------------------------------

def test_no_emails_gives_an_empty_summary(conn):
    assert run_sweep(conn, [], FAKE_PASSWORD) == SweepSummary()


def test_mixed_batch_is_counted_per_outcome(conn):
    summary = run_sweep(conn, mixed_batch(), FAKE_PASSWORD)

    assert summary == SweepSummary(parsed=2, failed=1, possible_duplicate=1, skipped=0, errors=0)
    assert not conn.closed, "run_sweep must not close the connection: the caller owns it"


# --- case 2: one transaction per email, committed ---------------------------

def test_every_outcome_is_committed_including_failed(db_url, conn):
    run_sweep(conn, mixed_batch(), FAKE_PASSWORD)

    seen = committed_statuses(db_url)
    assert seen["a"] == ("parsed", None)
    assert seen["c"] == ("parsed", None)
    assert seen["dup"] == ("possible_duplicate", None)
    assert seen["junk"][0] == "failed", "a failed email must be committed too"
    assert seen["junk"][1].startswith("not_a_pdf")
    assert committed_orders(db_url) == ["300001", "300002"]


def test_each_email_is_committed_before_the_next_is_taken(db_url, conn):
    seen_when_asked_for_second: dict = {}

    def source():
        yield email("first", "300001")
        # run_sweep is asking for the 2nd email: the 1st must already be committed
        seen_when_asked_for_second.update(committed_statuses(db_url))
        yield email("second", "300002")

    run_sweep(conn, source(), FAKE_PASSWORD)

    assert seen_when_asked_for_second == {"first": ("parsed", None)}, \
        "commit after EACH email, not once at the end"


def test_running_the_same_batch_again_skips_everything(db_url, conn):
    run_sweep(conn, mixed_batch(), FAKE_PASSWORD)
    before = committed_statuses(db_url)

    summary = run_sweep(conn, mixed_batch(), FAKE_PASSWORD)

    assert summary == SweepSummary(skipped=4)
    assert committed_statuses(db_url) == before
    assert committed_orders(db_url) == ["300001", "300002"]


# --- case 3: an unexpected error on one email --------------------------------

def _load_fails_on_second_call():
    """Patch load_transactions so the 2nd email hits a simulated DB error."""
    real = pipeline.load_transactions
    calls = {"n": 0}

    def fake(conn, raw_email_id, parsed):
        calls["n"] += 1
        if calls["n"] == 2:
            raise psycopg.errors.CheckViolation("simulated DB rejection")
        return real(conn, raw_email_id, parsed)

    return mock.patch.object(pipeline, "load_transactions", side_effect=fake)


def test_db_error_on_one_email_is_rolled_back_and_the_sweep_goes_on(db_url, conn):
    batch = [email("a", "300001"), email("boom", "300002"), email("c", "300003")]
    with _load_fails_on_second_call():
        summary = run_sweep(conn, batch, FAKE_PASSWORD)

    assert summary == SweepSummary(parsed=2, errors=1)
    seen = committed_statuses(db_url)
    assert "boom" not in seen, "the failing email must be rolled back: not even in raw_emails"
    assert seen["a"] == ("parsed", None)
    assert seen["c"] == ("parsed", None), "the email after the error must still be processed"
    assert committed_orders(db_url) == ["300001", "300003"]


def test_errors_are_logged_as_codes_only(db_url, conn, caplog):
    caplog.set_level(logging.DEBUG, logger=OUR_LOGGERS)
    batch = [email("a", "300001"), email("boom", "300002"), email("junk", pdf=b"not a pdf")]
    with _load_fails_on_second_call():
        run_sweep(conn, batch, FAKE_PASSWORD)

    ours = [r for r in caplog.records if r.name.startswith(OUR_LOGGERS)]
    error_lines = [r.getMessage() for r in ours if r.levelno >= logging.ERROR]
    assert any(PREFIX + "boom" in m and "CheckViolation" in m for m in error_lines), \
        "log which email failed (message_id) and the exception CLASS name"

    everything = "\n".join(r.getMessage() for r in ours)
    for secret in (FAKE_PASSWORD, "simulated DB rejection", "ACME", "300001", "300002", "4,955.28"):
        assert secret not in everything, "never log str(e), passwords or values from the PDF"


# --- case 4: errors that must stop the whole sweep --------------------------

def test_lost_connection_stops_the_sweep(db_url):
    c = psycopg.connect(db_url, connect_timeout=3)
    calls = []

    def dies(conn, mail, password):
        calls.append(mail.message_id)
        conn.close()                      # the DB went away mid-email
        raise psycopg.OperationalError("simulated: server closed the connection")

    with mock.patch.object(pipeline, "process_email", side_effect=dies):
        with pytest.raises(psycopg.OperationalError):
            run_sweep(c, [email("a"), email("b"), email("c")], FAKE_PASSWORD)

    assert calls == [PREFIX + "a"], "no point trying the next emails on a dead connection"


def test_ctrl_c_is_not_swallowed(db_url, conn):
    calls = []

    def interrupted(conn, mail, password):
        calls.append(mail.message_id)
        raise KeyboardInterrupt

    with mock.patch.object(pipeline, "process_email", side_effect=interrupted):
        with pytest.raises(KeyboardInterrupt):
            run_sweep(conn, [email("a"), email("b")], FAKE_PASSWORD)

    assert calls == [PREFIX + "a"]


def test_a_broken_source_stops_the_sweep_but_keeps_what_was_committed(db_url, conn):
    def source():
        yield email("a", "300001")
        raise RuntimeError("simulated: mailbox unreachable")

    with pytest.raises(RuntimeError):
        run_sweep(conn, source(), FAKE_PASSWORD)

    assert committed_statuses(db_url) == {"a": ("parsed", None)}
