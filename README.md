# dime-transaction-email-pipeline

> 🚧 Work in progress — this README is filled in as each stage is finished.

ELT pipeline that ingests Dime trade-confirmation emails, decrypts password-protected
PDF statements, and loads parsed trades into PostgreSQL.

## Pipeline

```
Gmail (readonly, incremental) → raw_emails → decrypt PDF → parse → validate / dedupe → transactions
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

- No real emails, names, account numbers, tokens or passwords are committed.
- Tests use synthetic PDFs encrypted with a fake password (`tests/pdf_factory.py`).
