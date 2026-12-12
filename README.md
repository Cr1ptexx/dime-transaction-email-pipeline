# dime-transaction-email-pipeline

[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)

Turn password-protected broker statements into clean, reconciled trade data.

This ELT pipeline reads trade-confirmation emails from Dime, a Thai broker for US stocks.
It decrypts the PDF statement in memory, parses every trade, checks that the numbers add up,
and loads the trades into PostgreSQL. Runs are idempotent, duplicates are flagged for review,
and the PDF and personal data never get stored.

The trades feed Polyfi, a personal finance hub in a separate repo. The two systems share
only the database schema.

<p align="center">
  <img src="docs/images/architecture.svg" width="100%"
       alt="Architecture: a Dime email is registered in raw_emails, then decrypted, parsed, and validated in memory, then loaded into transactions. Rejected emails are marked failed with an error code. Suspected duplicates are marked possible_duplicate.">
</p>

**Try it without a Gmail account.** Five synthetic emails run the whole pipeline end to end.
See [Run the demo](#run-the-demo).

**Not built yet:** the Gmail extractor (OAuth, `gmail.readonly`, incremental) and a scheduler
with alerts. The orchestrator accepts any iterable of emails, so Gmail plugs in the same way the
demo's `.eml` reader does, with no changes to the stages.

## How an email moves through the pipeline

`process_email` runs one email through every stage and records the result in `parse_status`.
`run_sweep` processes a batch and commits **one database transaction per email**, so one bad
email can't take the rest of the batch down.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> pending: email registered
    pending --> parsed: every stage passes
    pending --> failed: decrypt, parse, or validate rejects it
    pending --> possible_duplicate: a trade belongs to another email
    failed --> pending: manual reset after review
```

Every rejection stores a short code with a location, such as `fx_mismatch row=2 field=gross_thb`.
It never stores a value from the document.

## Key design decisions

The full reasoning is in [`docs/design-concept.md`](docs/design-concept.md) (written in Thai).

- **Register first, transform later.** Every email gets a row in `raw_emails` before it's parsed.
  If the parser has a bug or Dime changes its layout, fix the code and reprocess. Every trade
  traces back to the email it came from.
- **Keep raw data in Gmail, not in the database.** `raw_emails` stores the message ID, timestamps,
  and a SHA-256 hash of the attachment. Reprocessing fetches the email again by message ID and
  checks the hash. Broker PDF passwords are often derived from personal details, so an encrypted
  PDF isn't treated as safe to store.
- **Make every stage idempotent.** `ON CONFLICT (message_id)` and `ON CONFLICT (source_ref)` mean
  a second run gives the same result as the first.
- **Fail loudly instead of skipping.** Rejected emails become `failed` with a code. Suspected
  duplicates become `possible_duplicate` and wait for a person; nothing is deleted automatically.
- **Store money as `Decimal` and `NUMERIC`, never float.**
- **Let only the orchestrator commit.** Each stage takes input and returns output. Only `run_sweep`
  commits, so tests run the real code path and then roll back.

## Data quality checks

The parser checks that a value can be read. Validation checks that the values make sense
together, because a parser that reads the wrong column still produces normal-looking numbers.
The first failed rule rejects the whole document.

| Rule | Check | Error code |
|---|---|---|
| V0 | Transaction type has been seen in real statements (BUY, SEL) | `unverified_type` |
| V1 | `order_id` is unique within the document | `duplicate_order_in_document` |
| V2 | Amounts are in range, and the FX rate is above zero | `invalid_amount` |
| V3 | Units × price ≈ gross (USD) | `row_arithmetic_mismatch` |
| V4 | Net total matches the type, in USD and THB (BUY: gross + fee − WHT, SEL: gross − fee − WHT) | `row_arithmetic_mismatch` |
| V5 | Gross and fee in USD × FX rate ≈ the THB values | `fx_mismatch` |
| V6 | BUY rows add up to Total Buy, and SEL rows add up to Total Sell | `summary_mismatch` |
| V7 | Fee excluding VAT − discount ≈ fee after discount | `summary_mismatch` |
| V8 | Fee after discount + VAT ≈ the sum of row fees | `summary_mismatch` |
| V9 | Row withholding tax adds up to Withholding Tax | `summary_mismatch` |

### Why tolerance comes from printed precision

Printed values are already rounded, so each one can be off by up to half its last digit.
For sums, the tolerance adds those half-steps. For products, it uses first-order error
propagation: |b|·h(a) + |a|·h(b) + h(c).

A fixed ±0.01 doesn't work. Multiplying by an FX rate above 30 can move a correct THB value by
about 0.17, so ±0.01 would reject real, correct statements. A wide fixed tolerance would let
errors in small trades through.

## Run the demo

You need Python 3.10 or later and Docker. The demo doesn't need a Gmail account, a real PDF
password, or any real document.

1. Create a virtual environment and install the package:

   ```bash
   python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\Activate.ps1
   pip install -e ".[dev]"
   ```

2. Copy `.env.example` to `.env` and set `POSTGRES_PASSWORD`. The demo doesn't use
   `DIME_PDF_PASSWORD`. Don't commit `.env`.
3. Start PostgreSQL 16, which listens on `127.0.0.1` only:

   ```bash
   docker compose up -d
   ```

4. Create the schema:

   ```bash
   for f in migrations/*.sql; do
     docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' < "$f"
   done
   ```

   <details>
   <summary>Windows PowerShell</summary>

   ```powershell
   Get-ChildItem migrations\*.sql | ForEach-Object {
     Get-Content $_ | docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1'
   }
   ```
   </details>

5. Run the demo:

   ```bash
   python scripts/run_demo.py
   ```

Each of the five emails in [`tests/fixtures/demo/`](tests/fixtures/demo) takes a different path:

```
email                                        parse_status         trades  parse_error
----------------------------------------------------------------------------------------------------
demo-01-buy@example.invalid                  parsed                    1
demo-02-sell@example.invalid                 parsed                    1
demo-03-wrong-password@example.invalid       failed                    0  wrong_password
demo-04-bad-arithmetic@example.invalid       failed                    0  row_arithmetic_mismatch row=1 field=total_thb
demo-05-duplicate-order@example.invalid      possible_duplicate        0

parsed=2 failed=2 possible_duplicate=1 skipped=0 errors=0
```

Run it again and every email is `skipped`, with no change to the tables. To start over, run
`python scripts/run_demo.py --reset`.

[`scripts/make_demo_emls.py`](scripts/make_demo_emls.py) generates the demo emails. They use a fake
broker, a fake customer, and made-up numbers that reconcile like real statements, so validation
really checks them. A fake password locks each PDF. Only `04-bad-arithmetic` is broken on purpose.

## Tests

```bash
pytest -rs
```

Without a database, the database tests are skipped with a reason, so `pytest` works right after
you clone. CI runs on Python 3.11 and 3.12 against a temporary PostgreSQL 16. It applies every
migration to an empty database, runs `pytest -rs`, and then runs the demo twice to prove that
it's idempotent.

All test data is synthetic. `tests/pdf_factory.py` builds Dime-style PDFs in memory and encrypts
them with a fake password. Some cases break the numbers on purpose to prove that validation
catches them. Real statements (BUY and SEL) were tested only on a local machine; none are in this
repo.

## Data and privacy

This repo shows the design and the code, never the data.

- PDFs are decrypted and parsed in memory only. They never reach the database or the disk.
- `transactions` holds trade data only. The parser keeps the trade rows, the THB summary, and the
  FX line; it never copies the customer header or account number into any field.
- Logs and error columns hold codes and locations, never email content or amounts.
  GitHub Actions logs are public, which is one more reason for this rule.
- PostgreSQL listens on `127.0.0.1` only, and secrets live in `.env` only.

## Known limitations

- Only BUY and SEL documents have been tested. Other types (REW, EXC, EXP), several orders in one
  document, and a non-zero discount haven't been seen yet. V0 rejects unseen types instead of
  guessing.
- The pipeline assumes Dime's `order_id` is unique across documents. This isn't confirmed yet.
- THB amounts use the Bank of Thailand rate printed for tax purposes, not the rate actually paid.
  Polyfi needs the real FX cost from another source.
- There's no command yet to reset `failed` to `pending`. For now, it's a manual `UPDATE`.

## Tech stack

Python · PostgreSQL 16 · psycopg 3 · pikepdf · pdfplumber · pytest · Docker Compose · GitHub Actions
