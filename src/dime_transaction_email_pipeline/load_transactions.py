"""Load parsed trades into dime.transactions with a duplicate check (docs/design-concept.md section 8)."""

from __future__ import annotations

from enum import Enum

from dime_transaction_email_pipeline.parse import ParsedConfirmation


class LoadOutcome(str, Enum):
    INSERTED = "inserted"
    ALREADY_LOADED = "already_loaded"
    POSSIBLE_DUPLICATE = "possible_duplicate"


def load_transactions(conn, raw_email_id: int, parsed: ParsedConfirmation) -> LoadOutcome:
    sql = """
        INSERT INTO dime.transactions(
            raw_email_id,
            source_ref,
            units,
            settlement_date,
            transaction_type,
            symbol,
            exchange,
            currency,
            unit_price,
            gross_usd,
            total_usd,
            gross_thb,
            total_thb,
            fee_usd,
            wht_usd,
            fee_thb,
            wht_thb,
            tax_fx_rate,
            tax_fx_date
        )
        VALUES(%s, %s, %s, %s, %s, %s, %s ,%s ,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (source_ref) DO NOTHING
            RETURNING id
    """
    with conn.cursor() as cur:
        refs = [t.order_id for t in parsed.trades]
        cur.execute(
            "SELECT source_ref , raw_email_id FROM dime.transactions WHERE source_ref = ANY(%s)", (refs,),
        )
        existing = cur.fetchall()
        for ref, owner in existing:
            if owner != raw_email_id:
                return LoadOutcome.POSSIBLE_DUPLICATE
        inserted = 0
        for t in parsed.trades:
            cur.execute(sql, (
                raw_email_id,
                t.order_id,
                t.units,
                t.settlement_date,
                t.transaction_type,
                t.symbol,
                t.exchange,
                t.currency,
                t.unit_price,
                t.gross_usd,
                t.total_usd,
                t.gross_thb,
                t.total_thb,
                t.fee_usd,
                t.wht_usd,
                t.fee_thb,
                t.wht_thb,
                parsed.tax_fx_rate,
                parsed.tax_fx_date
            ))
            if cur.fetchone():
                inserted+=1
        if inserted > 0:
            return LoadOutcome.INSERTED
        else:
            return LoadOutcome.ALREADY_LOADED