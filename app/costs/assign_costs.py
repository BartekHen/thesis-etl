"""Przypisanie kosztow zakupu do produktow z zamowien (tabela product_cost).

Grupy produktow, zrodla i koszty sa wczytywane z pliku data/produkty.csv
(app/costs/rules.py). Opcjonalnie data/koszty_historia.csv podaje koszt grupy
obowiazujacy od danej daty (tabela product_cost_history) - wtedy zamowienie
dostaje koszt z dnia sprzedazy.

Uruchomienie: python -m app.cli costs  (albo python -m app.costs.assign_costs)
"""

import csv
import logging
import os
from datetime import date

from sqlalchemy import text

from app.costs.rules import classify, cost_source, is_break_even, unit_cost
from app.db import get_engine

log = logging.getLogger(__name__)
HISTORY_FILE = os.getenv("COST_HISTORY_FILE", "data/koszty_historia.csv")


def break_even_cost(c, key):
    """Koszt graniczny 1 szt.: taki, przy ktorym zysk produktu wynosi 0.

    koszt = (przychod netto - oplaty platformy) / liczba sprzedanych (niezwroconych) sztuk.
    Przychod i oplaty pozycji w v_item_profit nie zaleza od kosztu zakupu,
    wiec nie ma tu zaleznosci cyklicznej. Zaokraglenie do grosza moze dac
    wynik rzedu +-0,01 zl na sztuke.
    """
    row = c.execute(
        text("""
        SELECT sum(revenue_net) - sum(fees_net) AS margin,
               sum(quantity - returned_qty)       AS qty
        FROM v_item_profit WHERE product_key = :k
    """),
        {"k": key},
    ).one()
    if row.qty and row.qty > 0 and row.margin is not None:
        return round(row.margin / row.qty, 2)
    # brak sprzedazy w okresie (np. same zwroty/anulowania): srednia cena netto
    return c.execute(
        text("""
        SELECT round(sum(quantity * unit_price) / NULLIF(sum(quantity), 0) / 1.23, 2)
        FROM order_item WHERE lower(trim(name)) = :k
    """),
        {"k": key},
    ).scalar()


def load_history(c, path=HISTORY_FILE) -> int:
    """Wczytuje data/koszty_historia.csv (grupa;od;koszt_netto;zrodlo_kosztu) do product_cost_history.
    Brak pliku = brak historii (jedna stawka dla grupy, jak dotad)."""
    c.execute(text("DELETE FROM product_cost_history"))
    if not os.path.exists(path):
        return 0
    n = 0
    with open(path, encoding="utf-8-sig", newline="") as f:
        lines = (ln for ln in f if ln.strip() and not ln.lstrip().startswith("#"))
        for row in csv.DictReader(lines, delimiter=";"):
            c.execute(
                text("""
                INSERT INTO product_cost_history (product_group, valid_from, unit_cost_net, cost_source)
                VALUES (:g, :d, :u, :s)
            """),
                {
                    "g": row["grupa"].strip(),
                    "d": date.fromisoformat(row["od"].strip()),
                    "u": float(row["koszt_netto"].replace(",", ".")),
                    "s": (row.get("zrodlo_kosztu") or "").strip() or None,
                },
            )
            n += 1
    return n


def _upsert(c, k, cost, g):
    c.execute(
        text("""
        INSERT INTO product_cost (product_key, unit_cost_net, product_group, cost_source)
        VALUES (:k, :u, :g, :s)
        ON CONFLICT (product_key) DO UPDATE
        SET unit_cost_net = EXCLUDED.unit_cost_net,
            product_group = EXCLUDED.product_group,
            cost_source   = EXCLUDED.cost_source
    """),
        {"k": k, "u": cost, "g": g, "s": cost_source(g)},
    )


def run():
    ok, skipped, be_keys = 0, [], []
    with get_engine().begin() as c:
        hist = load_history(c)
        keys = [
            r[0]
            for r in c.execute(
                text("SELECT DISTINCT lower(trim(name)) FROM order_item WHERE name IS NOT NULL")
            )
        ]
        # 1. produkty z kosztem z pliku
        for k in keys:
            g = classify(k)
            if g is None:
                skipped.append(k)
                continue
            if is_break_even(g):
                be_keys.append((k, g))
                continue
            _upsert(c, k, unit_cost(g), g)
            ok += 1
        # 2. produkty z progiem rentownosci - potrzebuja oplat z widoku
        for k, g in be_keys:
            _upsert(c, k, 0, g)  # tymczasowo, zeby produkt mial grupe w widoku
        for k, g in be_keys:
            _upsert(c, k, break_even_cost(c, k), g)
            ok += 1
    print("Przypisano kosztow:", ok, f"(w tym prog rentownosci: {len(be_keys)})")
    if hist:
        print("Wpisy historii kosztow:", hist)
    print("Bez kosztu:", len(skipped))
    for k in skipped:
        print("  -", k)


if __name__ == "__main__":
    run()
