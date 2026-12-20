import argparse
import json

from sqlalchemy import text

from app.auth import get_access_token
from app.db import get_engine
from app.etl.runner import etl_run
from app.http import allegro_get
from app.logging_config import setup_logging

PAGE = 100


def fetch_offers(token):
    offset = 0
    while True:
        data = allegro_get("/sale/offers", token, {"limit": PAGE, "offset": offset})
        offers = data.get("offers", [])
        yield from offers
        if len(offers) < PAGE:
            break
        offset += PAGE


def upsert_offer(conn, channel_id, o):
    """Zapisuje oferte. Zwraca True, gdy oferta jest nowa."""
    price = (o.get("sellingMode") or {}).get("price") or {}
    return conn.execute(
        text("""
        INSERT INTO offer
            (channel_id, external_id, title, price, currency, status,
             updated_at, raw_payload)
        VALUES (:ch, :ext, :t, :p, :cur, :st, :upd, CAST(:raw AS jsonb))
        ON CONFLICT (channel_id, external_id) DO UPDATE SET
            title = EXCLUDED.title,
            price = EXCLUDED.price,
            currency = EXCLUDED.currency,
            status = EXCLUDED.status,
            updated_at = EXCLUDED.updated_at,
            raw_payload = EXCLUDED.raw_payload
        RETURNING (xmax = 0)
    """),
        {
            "ch": channel_id,
            "ext": o["id"],
            "t": o.get("name"),
            "p": price.get("amount"),
            "cur": price.get("currency", "PLN"),
            "st": (o.get("publication") or {}).get("status"),
            "upd": o.get("updatedAt"),
            "raw": json.dumps(o),
        },
    ).scalar()


def link_items(conn):
    """Powiazanie pozycji zamowien z ofertami (po identyfikatorze oferty)."""
    conn.execute(
        text("""
        UPDATE order_item oi
        SET offer_id = ofr.offer_id
        FROM customer_order co, offer ofr
        WHERE oi.order_id = co.order_id
          AND co.channel_id = ofr.channel_id
          AND oi.offer_external_id = ofr.external_id
          AND oi.offer_id IS NULL
    """)
    )


def run(channel_id):
    engine = get_engine()
    token = get_access_token(channel_id)
    with etl_run(engine, channel_id, "offers") as run:
        with engine.begin() as c:
            for o in fetch_offers(token):
                run.read += 1
                if upsert_offer(c, channel_id, o):
                    run.inserted += 1
                else:
                    run.updated += 1
            link_items(c)
    return run


def main(argv=None):
    setup_logging()
    p = argparse.ArgumentParser()
    p.add_argument("--channel", type=int, required=True)
    run(p.parse_args(argv).channel)


if __name__ == "__main__":
    main()
