"""Import zamowien Allegro z eksportu CSV z panelu (Moje Allegro -> Zamowienia
-> raport zamowien, pliki orderReport-RRRRMMDD-RRRRMMDD.csv).

Po co: API Allegro (GET /order/checkout-forms) zwraca zamowienia tylko z
ostatnich 12 miesiecy, wiec starszej historii (np. 2025) nie da sie pobrac
przez app.etl.orders.

Uzycie:
    python -m app.etl.allegro_csv --channel 1 data/allegro_csv
    python -m app.etl.allegro_csv --channel 1 data/allegro_csv --dry-run

Zasady:
- Zapisujemy tylko dane sprzedazowe. Kolumny z danymi kupujacego (Buyer*,
  Delivery*Address*, Invoice*, notatki) sa pomijane - tak jak sanitize()
  w orders.py.
- Zamowienie, ktore juz jest w bazie (np. pobrane z API), NIE jest
  nadpisywane: ON CONFLICT DO NOTHING. Dane z API sa pelniejsze.
"""
import argparse
import csv
import glob
import json
import os
from collections import Counter

# Statusy anulowania w widoku v_order_profit: 'CANCELLED'.
# W API pole status ma wartosc READY_FOR_PROCESSING (oplacone) albo CANCELLED.
# CSV nie ma tego pola, ma status platnosci i status realizacji, wiec:
#   - platnosc nieukonczona/anulowana (IN_PROGRESS, CANCELLED) -> CANCELLED
#   - realizacja anulowana przez sprzedawce (SellerStatus CANCELLED) -> CANCELLED
#   - reszta (PAID, EXTERNAL_PAYMENT) -> READY_FOR_PROCESSING
UNPAID = {"IN_PROGRESS", "CANCELLED"}


def map_status(payment_status, seller_status):
    if payment_status in UNPAID or seller_status == "CANCELLED":
        return "CANCELLED"
    return "READY_FOR_PROCESSING"


def num(x):
    return float(x) if x not in (None, "") else None


def read_report(path):
    """Plik ma kilka sekcji, kazda z wlasnym naglowkiem zaczynajacym sie od
    'Type' (order, lineItem, uslugi dodatkowe, summary). Jak kilka arkuszy
    w jednym pliku Excela - czytamy naglowek i dopasowujemy do niego wiersze."""
    orders, items = {}, {}
    header = None
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            if not row:
                continue
            if row[0] == "Type":
                header = row
                continue
            rec = dict(zip(header, row))
            if row[0] == "order":
                orders[rec["OrderId"]] = rec
            elif row[0] == "lineItem" and "OfferId" in rec:
                items.setdefault(rec["OrderId"], []).append(rec)
    return orders, items


def to_order(o, lines):
    """Zamienia wiersz CSV na slownik w ksztalcie tabeli customer_order."""
    raw = {
        "id": o["OrderId"],
        "source": "allegro_csv",
        "marketplace": {"id": o.get("Marketplace")},
        "payment": {"status": o.get("PaymentStatus"),
                    "provider": o.get("PaymentProvider")},
        "fulfillment": {"status": o.get("SellerStatus"),
                        "provider": o.get("FulfillmentProvider")},
        "delivery": {"method": {"name": o.get("DeliveryMethod")},
                     "smart": o.get("Smart") == "yes"},
        "lineItems": [{
            "id": li.get("LineItemId"),
            "offer": {"id": li.get("OfferId"), "name": li.get("Name")},
            "quantity": int(li.get("Quantity") or 1),
            "price": {"amount": li.get("Price"), "currency": li.get("Currency")},
            "taxRate": li.get("TaxRate"),
            "returnsQuantity": int(li.get("ReturnsQuantity") or 0),
        } for li in lines],
    }
    return {
        "ext": o["OrderId"],
        "at": o["OrderDate"],
        "st": map_status(o.get("PaymentStatus"), o.get("SellerStatus")),
        "tot": num(o.get("TotalToPayAmount")),
        "cur": o.get("TotalToPayCurrency") or "PLN",
        "ship": num(o.get("DeliveryAmount")),
        "raw": json.dumps(raw, ensure_ascii=False),
        "items": [{
            "oe": li.get("OfferId"),
            "n": li.get("Name"),
            "q": int(li.get("Quantity") or 1),
            "p": num(li.get("Price")),
        } for li in lines],
    }


def load_all(paths):
    files = []
    for p in paths:
        files += sorted(glob.glob(os.path.join(p, "*.csv"))) if os.path.isdir(p) else [p]
    orders = {}
    for f in files:
        o, it = read_report(f)
        for oid, rec in o.items():
            orders[oid] = to_order(rec, it.get(oid, []))
    return files, orders


def insert(conn, channel_id, o):
    from sqlalchemy import text
    order_id = conn.execute(text("""
        INSERT INTO customer_order
            (channel_id, external_id, ordered_at, status, total_amount,
             currency, shipping_cost, raw_payload)
        VALUES (:ch, :ext, :at, :st, :tot, :cur, :ship, CAST(:raw AS jsonb))
        ON CONFLICT (channel_id, external_id) DO NOTHING
        RETURNING order_id
    """), {"ch": channel_id, **{k: o[k] for k in
                                ("ext", "at", "st", "tot", "cur", "ship", "raw")}}
    ).scalar()
    if order_id is None:          # juz bylo w bazie -> pomijamy
        return False
    for li in o["items"]:
        conn.execute(text("""
            INSERT INTO order_item
                (order_id, offer_external_id, name, quantity, unit_price)
            VALUES (:o, :oe, :n, :q, :p)
        """), {"o": order_id, **li})
    return True


def run(channel_id, paths, dry_run=False):
    files, orders = load_all(paths)
    per_month = Counter(o["at"][:7] for o in orders.values())
    print(f"Plikow: {len(files)}, zamowien w CSV: {len(orders)}")
    for m in sorted(per_month):
        print(f"  {m}: {per_month[m]}")
    print("Statusy:", dict(Counter(o["st"] for o in orders.values())))
    if dry_run:
        return

    from sqlalchemy import text
    from app.db import get_engine
    from app.etl.orders import link_fees
    engine = get_engine()
    with engine.begin() as c:
        run_id = c.execute(text("""
            INSERT INTO etl_run (channel_id, entity, status)
            VALUES (:ch, 'orders_csv', 'running') RETURNING run_id
        """), {"ch": channel_id}).scalar()

    added = 0
    try:
        with engine.begin() as c:
            for o in orders.values():
                added += insert(c, channel_id, o)
            link_fees(c, channel_id)
        status, error = "ok", None
    except Exception as e:
        status, error = "error", str(e)[:500]

    with engine.begin() as c:
        c.execute(text("""
            UPDATE etl_run SET finished_at = now(), rows_loaded = :n,
                   status = :s, error = :e WHERE run_id = :r
        """), {"n": added, "s": status, "e": error, "r": run_id})
    print(f"Kanal {channel_id}: {status}, dodanych: {added}, "
          f"pominietych (juz w bazie): {len(orders) - added}", error or "")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--channel", type=int, required=True)
    p.add_argument("paths", nargs="+", help="pliki CSV albo folder z plikami")
    p.add_argument("--dry-run", action="store_true",
                   help="tylko policz, nic nie zapisuj do bazy")
    a = p.parse_args()
    run(a.channel, a.paths, a.dry_run)
