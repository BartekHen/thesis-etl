"""ETL zwrotow konsumenckich Allegro (GET /order/customer-returns).

Zwroty z 2025 sa w eksporcie CSV (lineItems.returnsQuantity) i trafiaja do
order_return z migracji sql/09_returns_costs.sql. Ten modul pobiera zwroty
z API (okno 12 miesiecy, jak zamowienia). Zakres OAuth: allegro:api:orders:read.
Dane kupujacego (buyer, parcels z adresami) sa usuwane przed zapisem.

Uzycie: python -m app.etl.returns --channel 1
"""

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


def sanitize(r: dict) -> dict:
    out = {k: v for k, v in r.items() if k not in ("buyer", "parcels", "refund")}
    if isinstance(r.get("refund"), dict):
        # zostawiamy tylko kwote zwrotu, bez danych konta bankowego
        out["refund"] = {"value": r["refund"].get("value")}
    return out


def fetch_returns(token, since_iso):
    offset = 0
    while True:
        data = allegro_get(
            "/order/customer-returns",
            token,
            {"limit": PAGE, "offset": offset, "createdAt.gte": since_iso},
        )
        rows = data.get("customerReturns", [])
        yield from rows
        if len(rows) < PAGE:
            break
        offset += PAGE


def upsert_return(conn, channel_id, r) -> tuple[int, int]:
    """Zapisuje pozycje zwrotu. Zwraca (nowe, zaktualizowane)."""
    ins = upd = 0
    raw = json.dumps(sanitize(r))
    for n, item in enumerate(r.get("items") or []):
        qty = int(item.get("quantity") or 0)
        if qty <= 0:
            continue
        new = conn.execute(
            text("""
            INSERT INTO order_return (channel_id, order_id, external_id, offer_external_id,
                                      quantity, status, returned_at, source, raw_payload)
            VALUES (:ch,
                    (SELECT order_id FROM customer_order WHERE channel_id = :ch AND external_id = :oid),
                    :ext, :offer, :q, :st, :at, 'allegro_api', CAST(:raw AS jsonb))
            ON CONFLICT (channel_id, external_id) DO UPDATE SET
                order_id = EXCLUDED.order_id, quantity = EXCLUDED.quantity,
                status = EXCLUDED.status, raw_payload = EXCLUDED.raw_payload
            RETURNING (xmax = 0)
        """),
            {
                "ch": channel_id,
                "oid": r.get("orderId"),
                "ext": f"{r['id']}:{item.get('offerId') or n}",
                "offer": item.get("offerId"),
                "q": qty,
                "st": item.get("status") or r.get("status"),
                "at": r.get("createdAt"),
                "raw": raw,
            },
        ).scalar()
        ins += bool(new)
        upd += not new
    return ins, upd


def link_returns(conn, channel_id):
    """Laczy zwroty pobrane wczesniej niz zamowienie."""
    conn.execute(
        text("""
        UPDATE order_return r SET order_id = co.order_id
        FROM customer_order co
        WHERE r.channel_id = :ch AND r.order_id IS NULL AND co.channel_id = r.channel_id
          AND co.external_id = r.raw_payload ->> 'orderId'
    """),
        {"ch": channel_id},
    )


def run(channel_id, days=365):
    engine = get_engine()
    token = get_access_token(channel_id)
    with engine.connect() as c:
        last = last_ok_start(c, channel_id, "returns")
    since = (last - timedelta(days=2)) if last else datetime.now(UTC) - timedelta(days=days)
    since_iso = since.strftime("%Y-%m-%dT%H:%M:%S.000Z")

    with etl_run(engine, channel_id, "returns", window_from=since) as run:
        with engine.begin() as c:
            for r in fetch_returns(token, since_iso):
                run.read += 1
                i, u = upsert_return(c, channel_id, r)
                run.inserted += i
                run.updated += u
            link_returns(c, channel_id)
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
