# dime-transaction-email-pipeline

> 🚧 Work in progress — this README is filled in as each stage is finished.

ELT pipeline that ingests Dime trade-confirmation emails, decrypts password-protected
PDF statements, and loads parsed trades into PostgreSQL.

## Pipeline

```
Gmail (readonly, incremental) → raw_emails (metadata + sha256) → decrypt PDF (in memory) → parse → validate / dedupe → transactions
```

| Stage | Status |
|---|---|
| Decrypt PDF (in memory) | 🔨 in progress |
| Parse (pdfplumber + regex, Decimal) | ⏳ |
| Validate + duplicate check | ⏳ |
| PostgreSQL schema + idempotent loads | ⏳ |
| Gmail extract | ⏳ |
| Scheduler + alerts | ⏳ |

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env        # fill in your own values — never commit .env
docker compose up -d        # PostgreSQL
pytest
```

## PDF password

Dime statements are password-protected. Put the password in `.env` as `DIME_PDF_PASSWORD`.
It is never logged or written to disk. *(How Dime derives the password: TODO.)*

## Data & privacy

This repo shows the design and the code — never the data.

- **PDFs are not stored in the database.** Gmail stays the source of truth; `raw_emails` keeps only
  metadata (message ID, timestamps, sender, subject) and a SHA-256 fingerprint of the attachment.
  Reprocessing re-fetches the email from Gmail by message ID and checks the fingerprint.
  Broker PDF passwords are often derived from personal details, so an encrypted PDF is not treated as safe.
- PDFs are decrypted and parsed **in memory only** — nothing decrypted touches the disk.
- `transactions` holds trade data only — no names, addresses or account numbers.
- Logs and error columns contain status codes, never email content or amounts.
- PostgreSQL listens on `127.0.0.1` only.
- No real emails, names, account numbers, tokens or passwords are committed.
  Tests use synthetic PDFs encrypted with a fake password (`tests/pdf_factory.py`).

Design rationale: [`docs/design-concept.md`](docs/design-concept.md) (section 10).
