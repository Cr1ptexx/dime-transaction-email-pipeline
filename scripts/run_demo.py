"""Run the whole pipeline on the synthetic demo emails -- no Gmail account needed.

    docker compose up -d          # Postgres (migrations 001 + 002 applied)
    python scripts/run_demo.py    # first run: parsed / failed / possible_duplicate
    python scripts/run_demo.py    # second run: everything skipped (idempotent)
    python scripts/run_demo.py --reset   # delete the demo rows first, start over

Reads POSTGRES_* from the environment / .env. Does NOT need DIME_PDF_PASSWORD:
the demo PDFs are locked with the fake test password.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from dime_transaction_email_pipeline.eml_source import iter_eml_dir  # noqa: E402
from dime_transaction_email_pipeline.pipeline import run_sweep  # noqa: E402

DEMO_DIR = ROOT / "tests" / "fixtures" / "demo"
DEMO_PASSWORD = "test-pass-1234"   # the fake password from tests/pdf_factory.py, not a real one
DEMO_PREFIX = "demo-"


def database_url() -> str:
    load_dotenv()
    missing = [n for n in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB") if not os.environ.get(n)]
    if missing:
        sys.exit(f"Missing {', '.join(missing)} -- copy .env.example to .env (or export them).")
    return (
        f"postgresql://{os.environ['POSTGRES_USER']}:{os.environ['POSTGRES_PASSWORD']}"
        f"@{os.environ.get('POSTGRES_HOST', 'localhost')}:{os.environ.get('POSTGRES_PORT', '5432')}"
        f"/{os.environ['POSTGRES_DB']}"
    )


def tables_exist(conn) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('dime.raw_emails'), to_regclass('dime.transactions')")
        return all(cur.fetchone())


def reset(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM dime.transactions WHERE raw_email_id IN "
            "(SELECT id FROM dime.raw_emails WHERE message_id LIKE %s)", (DEMO_PREFIX + "%",))
        cur.execute("DELETE FROM dime.raw_emails WHERE message_id LIKE %s", (DEMO_PREFIX + "%",))
    conn.commit()


def report(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT r.message_id, r.parse_status, coalesce(r.parse_error, ''), count(t.id)
               FROM dime.raw_emails r
               LEFT JOIN dime.transactions t ON t.raw_email_id = r.id
               WHERE r.message_id LIKE %s
               GROUP BY r.id ORDER BY r.message_id""",
            (DEMO_PREFIX + "%",),
        )
        rows = cur.fetchall()
    print()
    print(f"{'email':<44} {'parse_status':<20} {'trades':>6}  parse_error")
    print("-" * 100)
    for message_id, status, error, trades in rows:
        print(f"{message_id:<44} {status:<20} {trades:>6}  {error}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", type=Path, default=DEMO_DIR, help="folder of .eml files")
    ap.add_argument("--reset", action="store_true", help="delete earlier demo rows before running")
    args = ap.parse_args()

    # INFO for this package only: pdfminer at DEBUG would log the PDF text itself
    logging.basicConfig(level=logging.WARNING, format="%(levelname)-5s %(message)s")
    logging.getLogger("dime_transaction_email_pipeline").setLevel(logging.INFO)

    try:
        conn = psycopg.connect(database_url(), connect_timeout=3)
    except psycopg.OperationalError:
        print("Postgres not reachable -- run `docker compose up -d` first.", file=sys.stderr)
        return 1

    with conn:
        if not tables_exist(conn):
            print("Tables missing -- apply migrations/001 and 002 first (see README).", file=sys.stderr)
            return 1
        if args.reset:
            reset(conn)
        summary = run_sweep(conn, iter_eml_dir(args.dir), DEMO_PASSWORD)
        report(conn)

    print()
    print(f"parsed={summary.parsed} failed={summary.failed} "
          f"possible_duplicate={summary.possible_duplicate} skipped={summary.skipped} errors={summary.errors}")
    return 1 if summary.errors else 0


if __name__ == "__main__":
    sys.exit(main())
