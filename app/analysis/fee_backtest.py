"""Eksperyment: dokladnosc szacowania oplat historycznych z faktur (app/etl/fee_estimate.py).

Pytanie: jak bardzo oplata przypisana zamowieniu metoda "faktura miesieczna
rozdzielona proporcjonalnie do wartosci" rozni sie od prawdziwej oplaty z API?

Zbior testowy: zamowienia Allegro z grudnia 2025 r. - jedyny pelny miesiac,
dla ktorego sa jednoczesnie faktura i oplaty kazdego zamowienia z API
(API billingu zaczyna sie 07.11.2025, wiec listopad jest niepelny).
Parametr "udzial prowizji/wysylki/zwrotow w fakturze" liczony jest wylacznie
z oplat 2026 r. (zbior parametrow), zeby nie korzystac z danych testowych.

Dwa warianty metody:
  A) stawka z faktury tego miesiaca (jak dla 03-12.2025),
  B) srednia stawka z innych miesiecy (jak dla 01-02.2025 bez faktury).

Miary (na zamowienie, kwoty brutto, zl):
  MAE  = suma |szacunek - API| / liczba zamowien
  WAPE = 100% * suma |szacunek - API| / suma |API|
  blad sumy miesiaca = (suma szacunku - suma API) / suma API

Uzycie: python -m app.analysis.fee_backtest [--csv wynik.csv]
"""
import argparse
import csv
from collections import defaultdict

from sqlalchemy import text

from app.db import get_engine
from app.etl.fee_estimate import INVOICES, load_invoices

TEST_MONTHS = ["2025-12"]
CORE = ("commission", "shipping", "refund")


def core_share_2026(c) -> float:
    a, b = c.execute(
        text("""
        SELECT -sum(f.amount) FILTER (WHERE t.fee_group IN ('commission','shipping','refund')),
               -sum(f.amount) FILTER (WHERE t.fee_group IN ('commission','shipping','refund',
                                                            'promotion','subscription'))
        FROM fee f JOIN fee_type t ON t.type_id = f.fee_type
        JOIN channel ch ON ch.channel_id = f.channel_id
        WHERE ch.platform = 'allegro' AND f.booked_at >= '2026-01-01'
    """)
    ).one()
    return float(a) / float(b)


def orders(c):
    return c.execute(
        text("""
        SELECT co.order_id, co.channel_id, co.total_amount,
               to_char(co.ordered_at AT TIME ZONE 'Europe/Warsaw', 'YYYY-MM') AS m,
               COALESCE((SELECT -sum(f.amount) FROM fee f JOIN fee_type t ON t.type_id = f.fee_type
                         WHERE f.order_id = co.order_id AND t.fee_group IN :core), 0) AS api_fee,
               EXISTS (SELECT 1 FROM fee f JOIN fee_type t ON t.type_id = f.fee_type
                       WHERE f.order_id = co.order_id AND t.fee_group = 'commission') AS has_api
        FROM customer_order co JOIN channel ch ON ch.channel_id = co.channel_id
        WHERE ch.platform = 'allegro' AND co.status <> 'CANCELLED'
          AND co.ordered_at >= '2025-01-01' AND co.ordered_at < '2026-01-01'
    """).bindparams(core=CORE)
    ).fetchall()


def metrics(pairs):
    n = len(pairs)
    abs_err = sum(abs(e - r) for e, r in pairs)
    ref = sum(abs(r) for _, r in pairs)
    tot_e, tot_r = sum(e for e, _ in pairs), sum(r for _, r in pairs)
    return {
        "n": n,
        "mae": abs_err / n if n else None,
        "wape": 100 * abs_err / ref if ref else None,
        "suma_szacunek": tot_e,
        "suma_api": tot_r,
        "blad_sumy_pct": 100 * (tot_e - tot_r) / tot_r if tot_r else None,
    }


def run(csv_path=None):
    inv = load_invoices(INVOICES)
    with get_engine().connect() as c:
        share = core_share_2026(c)
        rows = orders(c)

    rev = defaultdict(float)
    for o in rows:
        rev[(o.channel_id, o.m)] += float(o.total_amount)
    rate = {k: b * share / rev[k] for k, (b, _) in inv.items() if rev.get(k)}

    print(f"Udzial prowizji/wysylki/zwrotow w fakturze (z oplat 2026): {share:.2%}")
    out = []
    for m in TEST_MONTHS:
        for ch in sorted({o.channel_id for o in rows}):
            test = [o for o in rows if o.m == m and o.channel_id == ch and o.has_api]
            if not test or (ch, m) not in rate:
                continue
            others = [k for k in rate if k[0] == ch and k[1] != m]
            avg = sum(inv[k][0] * share for k in others) / sum(rev[k] for k in others) if others else None
            for wariant, r in (("A_faktura_miesiaca", rate[(ch, m)]), ("B_srednia_stawka", avg)):
                if r is None:
                    continue
                pairs = [(r * float(o.total_amount), float(o.api_fee)) for o in test]
                res = {"kanal": ch, "miesiac": m, "wariant": wariant, "stawka_pct": 100 * r, **metrics(pairs)}
                out.append(res)
                print(
                    f"kanal {ch} {m} {wariant:20} n={res['n']:>3} stawka={res['stawka_pct']:.2f}% "
                    f"MAE={res['mae']:.2f} zl  WAPE={res['wape']:.1f}%  "
                    f"suma: szacunek {res['suma_szacunek']:.2f} / API {res['suma_api']:.2f} "
                    f"({res['blad_sumy_pct']:+.2f}%)"
                )
    if csv_path and out:
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0]), delimiter=";")
            w.writeheader()
            w.writerows(out)
        print("Zapisano:", csv_path)
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--csv")
    run(p.parse_args().csv)
