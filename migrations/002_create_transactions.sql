BEGIN;

CREATE TABLE IF NOT EXISTS dime.transactions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    raw_email_id BIGINT NOT NULL REFERENCES dime.raw_emails (id),
    source_ref TEXT NOT NULL UNIQUE,
    units NUMERIC NOT NULL CHECK (units > 0),
    settlement_date DATE NOT NULL,
    transaction_type TEXT NOT NULL
        CHECK (transaction_type IN ('BUY','SEL')),
    symbol TEXT NOT NULL,
    exchange TEXT NOT NULL,
    currency TEXT NOT NULL
        CHECK (currency = 'USD'),
    unit_price NUMERIC NOT NULL CHECK (unit_price > 0),
    gross_usd NUMERIC NOT NULL CHECK
    (gross_usd > 0),
    total_usd NUMERIC NOT NULL CHECK (total_usd > 0),
    gross_thb NUMERIC NOT NULL CHECK (gross_thb > 0),
    total_thb NUMERIC NOT NULL CHECK (total_thb > 0),

    fee_usd NUMERIC NOT NULL CHECK (fee_usd >= 0),
    wht_usd NUMERIC NOT NULL CHECK
    (wht_usd >= 0),
    fee_thb NUMERIC NOT NULL CHECK (fee_thb >= 0),
    wht_thb NUMERIC NOT NULL CHECK (wht_thb >= 0),

    tax_fx_rate NUMERIC NOT NULL CHECK (tax_fx_rate > 0),
    tax_fx_date DATE NOT NULL,

    loaded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS transactions_raw_email_id_idx
    ON dime.transactions (raw_email_id);

COMMIT;