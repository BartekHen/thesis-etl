"""ETL zamowien Empik Marketplace (platforma Mirakl, endpoint OR11 GET /api/orders).

Prowizje Empiku sa w samych zamowieniach (total_commission), wiec ten sam
skrypt zapisuje tez opłaty do tabeli fee - osobny endpoint billingu nie jest
potrzebny.

Uzycie: python -m app.etl.empik_orders --channel 3 --days 400
"""

import argparse
import json
import os
from datetime import UTC, datetime, timedelta

from dotenv import load_dotenv
from sqlalchemy import text

from app.config import require
from app.db import get_engine
from app.etl.runner import etl_run, last_ok_start
from app.http import get_json
from app.logging_config import setup_logging

load_dotenv()

API = os.getenv("EMPIK_API_URL", "https://marketplace.empik.com")
PAGE = 100
FEE_TYPE = "EMPIK_COM"  # wlasny kod typu oplaty: prowizja Empiku


def empik_get(path, params=None):
    """GET do API Mirakl. Autoryzacja: staly klucz API w naglowku (bez OAuth)."""
    return get_json(
        f"{API}{path}",
        headers={"Authorization": os.environ["EMPIK_API_KEY"], "Accept": "application/json"},
        params=params,
        path=path,
    )


def sanitize(order):
    """Usuwa dane osobowe kupujacego przed zapisem do bazy."""
    o = dict(order)
    # order_additional_fields zawiera e-mail (wykryte testem WN-3, 10.12.2026)
    for k in (
        "customer",
        "customer_notification_email",
        "billing_address",
        "shipping_address",
        "order_additional_fields",
    ):
        o.pop(k, None)
    return o


def fetch_orders(since_iso):
    """Pobiera zamowienia strona po stronie (paginacja offsetowa)."""
    offset = 0
    while True:
        data = empik_get("/api/orders", {"start_update_date": since_iso, "max": PAGE, "offset": offset})
        orders = data.get("orders", [])
        yield from orders
        offset += len(orders)
        if not orders or offset >= data.get("total_count", 0):
            break


def ensure_fee_type(conn):
    """Typ oplaty Empiku w slowniku fee_type, w grupie 'commission'
    (dzieki temu widok v_order_profit liczy go tak jak prowizje Allegro)."""
    conn.execute(
        text("""
        INSERT INTO fee_type (type_id, name, fee_group)
        VALUES (:t, 'Prowizja Empik Marketplace', 'commission')
        ON CONFLICT (type_id) DO NOTHING
    """),
        {"t": FEE_TYPE},
    )


def upsert_order(conn, channel_id, o):
    """Zapisuje zamowienie, pozycje i prowizje. Zwraca True, gdy zamowienie jest nowe."""
    order_id, inserted = conn.execute(
        text("""
        INSERT INTO customer_order
            (channel_id, external_id, ordered_at, status, total_amount,
             currency, shipping_cost, raw_payload)
        VALUES (:ch, :ext, :at, :st, :tot, :cur, :ship, CAST(:raw AS jsonb))
        ON CONFLICT (channel_id, external_id) DO UPDATE SET
            status = EXCLUDED.status,
            total_amount = EXCLUDED.total_amount,
            shipping_cost = EXCLUDED.shipping_cost,
            raw_payload = EXCLUDED.raw_payload
        RETURNING order_id, (xmax = 0)
    """),
        {
            "ch": channel_id,
            "ext": o["order_id"],
            "at": o.get("created_date"),
            "st": o.get("order_state"),
            "tot": o.get("total_price"),
            "cur": o.get("currency_iso_code", "PLN"),
            "ship": o.get("shipping_price"),
            "raw": json.dumps(sanitize(o)),
        },
    ).one()

    conn.execute(text("DELETE FROM order_item WHERE order_id = :o"), {"o": order_id})
    for line in o.get("order_lines") or []:
        qty = line.get("quantity") or 1
        unit = line.get("price_unit")
        if unit is None:  # 'price' to wartosc calej linii
            unit = (line.get("price") or 0) / qty
        conn.execute(
            text("""
            INSERT INTO order_item
                (order_id, offer_external_id, name, quantity, unit_price)
            VALUES (:o, :oe, :n, :q, :p)
        """),
            {"o": order_id, "oe": line.get("offer_sku"), "n": line.get("product_title"), "q": qty, "p": unit},
        )

    # prowizja jako koszt: kwota ujemna, tak jak oplaty z billingu Allegro
    commission = o.get("total_commission")
    if commission:
        conn.execute(
            text("""
            INSERT INTO fee (channel_id, order_id, external_id, fee_type,
                             amount, booked_at)
            VALUES (:ch, :o, :ext, :t, :amt, :at)
            ON CONFLICT (channel_id, external_id) DO UPDATE SET
                amount = EXCLUDED.amount, order_id = EXCLUDED.order_id
        """),
            {
                "ch": channel_id,
                "o": order_id,
                "ext": f"{o['order_id']}-COMMISSION",
                "t": FEE_TYPE,
                "amt": -abs(commission),
                "at": o.get("created_date"),
            },
        )
    return bool(inserted)


def run(channel_id, days=400):
    require("db", "empik")
    engine = get_engine()

    with engine.connect() as c:
        last = last_ok_start(c, channel_id, "orders")
    since = (last - timedelta(hours=1)) if last else datetime.now(UTC) - timedelta(days=days)
    since_iso = since.strftime("%Y-%m-%dT%H:%M:%SZ")

    with etl_run(engine, channel_id, "orders", window_from=since) as run:
        with engine.begin() as c:
            ensure_fee_type(c)
            for order in fetch_orders(since_iso):
                run.read += 1
                if upsert_order(c, channel_id, order):
                    run.inserted += 1
                else:
                    run.updated += 1
    return run


def main(argv=None):
    setup_logging()
    p = argparse.ArgumentParser()
    p.add_argument("--channel", type=int, required=True)
    p.add_argument("--days", type=int, default=400)
    a = p.parse_args(argv)
    run(a.channel, a.days)


if __name__ == "__main__":
    main()
