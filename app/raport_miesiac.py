"""Liczby z bazy za jeden miesiac - do recznego porownania z panelami
Allegro i Empik (testy WF-2, WF-3, WF-5, WF-7).

Uzycie: python -m app.raport_miesiac --miesiac 2026-06

Granice miesiaca liczone w czasie polskim (Europe/Warsaw), tak jak w panelach.
"""
import argparse
from datetime import date

import pandas as pd
from sqlalchemy import text

from app.db import get_engine

ZAMOWIENIA = """
SELECT co.channel_id                                            AS kanal,
       count(*)                                                 AS zamowien_wszystkich,
       count(*) FILTER (WHERE co.status IN ('CANCELLED', 'CANCELED', 'REFUSED'))
                                                                AS w_tym_anulowanych,
       sum(co.total_amount) FILTER (WHERE co.status NOT IN ('CANCELLED', 'CANCELED', 'REFUSED'))
                                                                AS wartosc_brutto,
       (SELECT sum(oi.quantity) FROM order_item oi
         JOIN customer_order c2 ON c2.order_id = oi.order_id
        WHERE c2.channel_id = co.channel_id
          AND c2.status NOT IN ('CANCELLED', 'CANCELED', 'REFUSED')
          AND (c2.ordered_at AT TIME ZONE 'Europe/Warsaw') >= :od
          AND (c2.ordered_at AT TIME ZONE 'Europe/Warsaw') <  :do)  AS sztuk
FROM customer_order co
WHERE (co.ordered_at AT TIME ZONE 'Europe/Warsaw') >= :od
  AND (co.ordered_at AT TIME ZONE 'Europe/Warsaw') <  :do
GROUP BY co.channel_id
ORDER BY 1
"""

# oplaty wg daty zaksiegowania (tak pokazuje je historia rachunku / billing)
OPLATY = """
SELECT f.channel_id                        AS kanal,
       coalesce(t.fee_group, 'BEZ GRUPY')  AS grupa_oplat,
       count(*)                            AS operacji,
       sum(f.amount)                       AS suma_zl
FROM fee f
LEFT JOIN fee_type t ON t.type_id = f.fee_type
WHERE (f.booked_at AT TIME ZONE 'Europe/Warsaw') >= :od
  AND (f.booked_at AT TIME ZONE 'Europe/Warsaw') <  :do
GROUP BY 1, 2
ORDER BY 1, 2
"""

ZYSK = """
SELECT channel_id         AS kanal,
       count(*)           AS zamowien,
       sum(revenue_net)   AS przychod_netto,
       sum(cogs_net)      AS koszt_zakupu,
       sum(fees_net)      AS oplaty_netto,
       sum(profit_net)    AS zysk_netto,
       round(100 * sum(profit_net) / nullif(sum(revenue_net), 0), 1) AS marza_proc
FROM v_order_profit
WHERE (ordered_at AT TIME ZONE 'Europe/Warsaw') >= :od
  AND (ordered_at AT TIME ZONE 'Europe/Warsaw') <  :do
GROUP BY 1
ORDER BY 1
"""


def granice(miesiac):
    r, m = (int(x) for x in miesiac.split("-"))
    od = date(r, m, 1)
    do = date(r + (m == 12), m % 12 + 1, 1)
    return od, do


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--miesiac", required=True, help="RRRR-MM, np. 2026-06")
    a = ap.parse_args()
    od, do = granice(a.miesiac)
    p = {"od": od, "do": do}
    pd.set_option("display.width", 200)
    with get_engine().connect() as c:
        for tytul, sql in (("ZAMOWIENIA (data zlozenia)", ZAMOWIENIA),
                           ("OPLATY (data zaksiegowania, kwoty brutto, minus = koszt)", OPLATY),
                           ("ZYSK (v_order_profit, bez anulowanych)", ZYSK)):
            df = pd.read_sql(text(sql), c, params=p)
            print(f"\n=== {tytul}: {od} - {do} (bez {do}) ===")
            print(df.to_string(index=False) if len(df) else "brak danych")
    print("\nKanaly: 1 = Allegro konto 1, 2 = Allegro konto 2, 3 = Empik")


if __name__ == "__main__":
    main()
