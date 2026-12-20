"""Szacunek oplat Allegro dla zamowien bez oplat z API (historia 2025).

Problem: API billingu i zamowien siega tylko 12 miesiecy wstecz. Dla zamowien
z 2025 (import z CSV, app.etl.allegro_csv) nie ma oplat per zamowienie.
Sa tylko miesieczne faktury Allegro z jedna kwota za caly miesiac
(data/allegro_faktury.csv, przepisane z PDF).

Metoda (jak rozdzielenie jednej kwoty na wiersze w Excelu wg udzialu):
1. Udzial prowizji/wysylki/zwrotow w calej fakturze liczymy z oplat API
   za 2025 (faktura obejmuje tez reklamy i abonament, ktorych widok
   v_order_profit nie liczy). Kontrola: oplaty API za 12.2025 = faktura 12.2025.
2. Stawka miesiaca = faktura brutto * udzial / wartosc zamowien brutto
   (wszystkie nieanulowane zamowienia konta w tym miesiacu).
3. Miesiace bez faktury (np. 01-02.2025, konto 2): srednia stawka z miesiecy
   z fakturami.
4. Oplata zamowienia = -(stawka * total_amount), typ FV_SZAC, grupa
   'invoice_estimate'. Tylko zamowienia sprzed 2026 bez prowizji z API.

Uzycie:
    python -m app.etl.fee_estimate --dry-run   # tylko tabela stawek
    python -m app.etl.fee_estimate             # zapis do tabeli fee
Skrypt mozna uruchamiac wielokrotnie: najpierw usuwa poprzedni szacunek.
"""

import argparse
import csv
import json
from collections import defaultdict

from sqlalchemy import text

from app.db import get_engine

INVOICES = "data/allegro_faktury.csv"
TYPE_ID = "FV_SZAC"
UNTIL = "2026-01-01"  # szacujemy tylko zamowienia sprzed tej daty


def load_invoices(path):
    inv = {}
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            inv[(int(r["channel_id"]), r["miesiac"])] = (float(r["brutto"]), r["numer_faktury"])
    return inv


def core_share(c):
    """Jaka czesc oplat (bez technicznych) to prowizja + wysylka + zwroty."""
    row = c.execute(
        text("""
        SELECT -sum(f.amount) FILTER (WHERE t.fee_group IN
                    ('commission', 'shipping', 'refund')),
               -sum(f.amount) FILTER (WHERE t.fee_group IN
                    ('commission', 'shipping', 'refund',
                     'promotion', 'subscription'))
        FROM fee f JOIN fee_type t ON t.type_id = f.fee_type
        JOIN channel ch ON ch.channel_id = f.channel_id
        WHERE ch.platform = 'allegro' AND f.booked_at < :until
    """),
        {"until": UNTIL},
    ).fetchone()
    core, total = row
    return float(core / total) if core and total else 1.0


def run(dry_run=False):
    inv = load_invoices(INVOICES)
    engine = get_engine()
    with engine.begin() as c:
        share = core_share(c)
        orders = c.execute(
            text("""
            SELECT co.order_id, co.channel_id, co.external_id, co.total_amount,
                   to_char(co.ordered_at AT TIME ZONE 'Europe/Warsaw', 'YYYY-MM') AS m,
                   -- czy jest prowizja z API (sama pozniejsza oplata za
                   -- wysylke/zwrot nie wystarczy - prowizji wtedy brakuje)
                   EXISTS (SELECT 1 FROM fee f
                           JOIN fee_type ft ON ft.type_id = f.fee_type
                           WHERE f.order_id = co.order_id
                             AND ft.fee_group = 'commission') AS has_api_fee
            FROM customer_order co
            JOIN channel ch ON ch.channel_id = co.channel_id
            WHERE ch.platform = 'allegro' AND co.ordered_at < :until
              AND co.status <> 'CANCELLED'
        """),
            {"until": UNTIL},
        ).fetchall()

    # wartosc wszystkich zamowien w miesiacu (jak SUMA.JEZELI w Excelu)
    rev: defaultdict[tuple, float] = defaultdict(float)
    for o in orders:
        rev[(o.channel_id, o.m)] += float(o.total_amount)

    rate = {k: b * share / rev[k] for k, (b, _) in inv.items() if rev.get(k)}
    inv_sum = sum(inv[k][0] * share for k in rate)
    avg_rate = inv_sum / sum(rev[k] for k in rate)

    print(f"Udzial prowizji/wysylki/zwrotow w fakturze: {share:.1%}")
    print(f"Srednia stawka z faktur: {avg_rate:.2%} wartosci zamowien")
    print("kanal miesiac  zam_bez_oplat  stawka  zrodlo")
    plan = []
    for o in orders:
        if o.has_api_fee:
            continue
        k = (o.channel_id, o.m)
        r = rate.get(k, avg_rate)
        plan.append((o, r, inv[k][1] if k in rate else None))
    summary: dict[tuple, list] = defaultdict(lambda: [0, 0.0, None])
    for o, r, nr in plan:
        s = summary[(o.channel_id, o.m)]
        s[0] += 1
        s[1] = r
        s[2] = nr or "srednia"
    for (ch, m), (n, r, src) in sorted(summary.items()):
        print(f"{ch:>5} {m}  {n:>13}  {r:6.2%}  {src}")
    total_fee = sum(r * float(o.total_amount) for o, r, _ in plan)
    print(f"Zamowien do oszacowania: {len(plan)}, suma oplat brutto: {total_fee:,.2f} zl")
    if dry_run:
        return

    with engine.begin() as c:
        c.execute(
            text("""
            INSERT INTO fee_type (type_id, name, fee_group)
            VALUES (:t, 'Szacunek oplat z miesiecznej faktury Allegro',
                    'invoice_estimate')
            ON CONFLICT (type_id) DO UPDATE SET fee_group = 'invoice_estimate'
        """),
            {"t": TYPE_ID},
        )
        c.execute(text("DELETE FROM fee WHERE fee_type = :t"), {"t": TYPE_ID})
        for o, r, nr in plan:
            c.execute(
                text("""
                INSERT INTO fee (channel_id, order_id, external_id, fee_type,
                                 amount, booked_at, raw_payload)
                VALUES (:ch, :o, :ext, :t, :a,
                        (CAST(:m || '-01' AS date) + interval '1 month - 1 day'),
                        CAST(:raw AS jsonb))
            """),
                {
                    "ch": o.channel_id,
                    "o": o.order_id,
                    "ext": f"{TYPE_ID}-{o.external_id}",
                    "t": TYPE_ID,
                    "a": -round(r * float(o.total_amount), 2),
                    "m": o.m,
                    "raw": json.dumps(
                        {
                            "stawka": round(r, 6),
                            "faktura": nr,
                            "udzial_prowizji": round(share, 4),
                            "metoda": "faktura" if nr else "srednia",
                        }
                    ),
                },
            )
    print("Zapisano szacunek oplat.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    run(p.parse_args().dry_run)
