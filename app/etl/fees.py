import argparse
import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from app.auth import get_access_token
from app.db import get_engine
from app.etl.runner import etl_run, last_ok_start
from app.http import allegro_get
from app.logging_config import setup_logging

PAGE = 100


def fetch_entries(token, since_iso):
    offset = 0
    while True:
        data = allegro_get(
            "/billing/billing-entries",
            token,
            {"limit": PAGE, "offset": offset, "occurredAt.gte": since_iso},
        )
        entries = data.get("billingEntries", [])
        yield from entries
        if len(entries) < PAGE:
            break
        offset += PAGE


def upsert_fee(conn, channel_id, e):
    """Zapisuje operacje rozliczeniowa. Zwraca True, gdy wpis jest nowy."""
    order_ext = (e.get("order") or {}).get("id")
    amount = (e.get("value") or {}).get("amount")
    return conn.execute(
        text("""
        INSERT INTO fee
            (channel_id, order_id, external_id, fee_type, amount,
             booked_at, raw_payload)
        VALUES (
            :ch,
            (SELECT order_id FROM customer_order
              WHERE channel_id = :ch AND external_id = :oext),
            :ext, :typ, :amt, :at, CAST(:raw AS jsonb))
        ON CONFLICT (channel_id, external_id) DO UPDATE SET
            order_id = EXCLUDED.order_id,
            fee_type = EXCLUDED.fee_type,
            amount = EXCLUDED.amount,
            raw_payload = EXCLUDED.raw_payload
        RETURNING (xmax = 0)
    """),
        {
            "ch": channel_id,
            "oext": order_ext,
            "ext": e["id"],
            "typ": (e.get("type") or {}).get("id"),
            "amt": amount,
            "at": e.get("occurredAt"),
            "raw": json.dumps(e),
        },
    ).scalar()


def run(channel_id, days=365):
    engine = get_engine()
    token = get_access_token(channel_id)

    with engine.connect() as c:
        last = last_ok_start(c, channel_id, "fees")
    # margines 2 dni: Allegro ksieguje czesc oplat z opoznieniem
    since = (last - timedelta(days=2)) if last else datetime.now(UTC) - timedelta(days=days)
    since_iso = since.strftime("%Y-%m-%dT%H:%M:%S.000Z")

    with etl_run(engine, channel_id, "fees", window_from=since) as run:
        with engine.begin() as c:
            for e in fetch_entries(token, since_iso):
                run.read += 1
                if upsert_fee(c, channel_id, e):
                    run.inserted += 1
                else:
                    run.updated += 1
    return run


def main(argv=None):
    setup_logging()
    p = argparse.ArgumentParser()
    p.add_argument("--channel", type=int, required=True)
    p.add_argument("--days", type=int, default=365)
    a = p.parse_args(argv)
    run(a.channel, a.days)


if __name__ == "__main__":
    main()
