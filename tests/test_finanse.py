"""Testy rachunku zysku (WF-7) na kontrolowanych danych: jedna i wiele pozycji,
kilka sztuk, zwrot czesciowy, oplacone anulowanie, historia kosztow,
podzial na pozycje bez powielania i zgodnosc co do grosza.

Kazdy test dziala w transakcji wycofywanej po tescie (fixture tx).
"""

import json
from decimal import Decimal as D

import pytest
from sqlalchemy import text


def _order(
    tx, ext, total, items, status="READY_FOR_PROCESSING", fulfillment="SENT", fee=None, day="2026-06-15"
):
    """items: lista (nazwa, ilosc, cena_brutto, koszt_netto_szt, grupa)."""
    oid = tx.execute(
        text("""
        INSERT INTO customer_order (channel_id, external_id, ordered_at, status, total_amount, raw_payload)
        VALUES (1, :e, CAST(:d AS timestamptz), :s, :t, CAST(:raw AS jsonb)) RETURNING order_id
    """),
        {
            "e": ext,
            "d": day + " 12:00+02",
            "s": status,
            "t": total,
            "raw": json.dumps({"fulfillment": {"status": fulfillment}}),
        },
    ).scalar()
    for n, (name, q, price, cost, group) in enumerate(items):
        tx.execute(
            text("""INSERT INTO order_item (order_id, offer_external_id, name, quantity, unit_price)
                    VALUES (:o, :off, :n, :q, :p)"""),
            {"o": oid, "off": f"{ext}-{n}", "n": name, "q": q, "p": price},
        )
        tx.execute(
            text("""INSERT INTO product_cost (product_key, unit_cost_net, product_group, cost_source)
                    VALUES (lower(trim(:n)), :c, :g, 'faktury_pl')
                    ON CONFLICT (product_key) DO UPDATE SET unit_cost_net = EXCLUDED.unit_cost_net,
                      product_group = EXCLUDED.product_group"""),
            {"n": name, "c": cost, "g": group},
        )
    if fee is not None:
        tx.execute(
            text(
                "INSERT INTO fee_type (type_id, fee_group) VALUES ('SUC','commission') ON CONFLICT DO NOTHING"
            )
        )
        tx.execute(
            text("""INSERT INTO fee (channel_id, order_id, external_id, fee_type, amount)
                    VALUES (1, :o, :e, 'SUC', :a)"""),
            {"o": oid, "e": ext + "-fee", "a": -fee},
        )
    return oid


def _v(tx, oid):
    return tx.execute(text("SELECT * FROM v_order_profit WHERE order_id = :o"), {"o": oid}).one_or_none()


def _items(tx, oid):
    return tx.execute(
        text("SELECT * FROM v_item_profit WHERE order_id = :o ORDER BY item_id"), {"o": oid}
    ).all()


def test_jedna_pozycja(tx):
    oid = _order(tx, "T-F1", 123.00, [("Test produkt A", 1, 123.00, 60.00, "t_a")], fee=12.30)
    v = _v(tx, oid)
    assert v.revenue_net == D("100.00") and v.cogs_net == D("60.00") and v.fees_net == D("10.00")
    assert v.profit_net == D("30.00")


def test_wiele_pozycji_bez_powielania_przychodu(tx):
    oid = _order(
        tx,
        "T-F2",
        600.00,
        [
            ("Test B1", 1, 100.00, 10, "t_b"),
            ("Test B2", 2, 100.00, 20, "t_b"),
            ("Test B3", 1, 300.00, 30, "t_b"),
        ],
        fee=61.50,
    )
    v, its = _v(tx, oid), _items(tx, oid)
    assert sum(i.revenue_net for i in its) == v.revenue_net  # 600/1.23, a nie 3 x 600
    assert sum(i.fees_net for i in its) == v.fees_net
    assert sum(i.cogs_net for i in its) == v.cogs_net == D("80.00")
    assert abs(sum(i.profit_net for i in its) - v.profit_net) <= D("0.02")


def test_zysk_rowny_skladnikom_co_do_grosza(tx):
    oid = _order(tx, "T-F3", 1519.98, [("Test C", 2, 759.99, 595.00, "t_c")], fee=102.83)
    v = _v(tx, oid)
    assert v.profit_net == v.revenue_net - v.cogs_net - v.fees_net


def test_zwrot_czesciowy_cofa_przychod_i_koszt(tx):
    oid = _order(tx, "T-F4", 246.00, [("Test D", 2, 123.00, 50.00, "t_d")], fee=24.60)
    before = _v(tx, oid)
    tx.execute(
        text("""INSERT INTO order_return (channel_id, order_id, external_id, offer_external_id, quantity, source)
                VALUES (1, :o, 'T-F4-r', 'T-F4-0', 1, 'test')"""),
        {"o": oid},
    )
    after = _v(tx, oid)
    assert after.revenue_net == before.revenue_net - D("100.00")
    assert after.cogs_net == before.cogs_net - D("50.00")
    assert after.returned_net == D("100.00") and after.returned_cogs_net == D("50.00")
    # wariant bez odzyskania towaru: koszt zwroconej sztuki zostaje
    assert after.profit_net_no_recovery == after.profit_net - D("50.00")
    it = _items(tx, oid)[0]
    assert it.returned_qty == 1 and it.cogs_net == D("50.00")


def test_zwrot_nie_przekracza_liczby_sztuk(tx):
    oid = _order(tx, "T-F5", 123.00, [("Test E", 1, 123.00, 50.00, "t_e")])
    tx.execute(
        text("""INSERT INTO order_return (channel_id, order_id, external_id, offer_external_id, quantity, source)
                VALUES (1, :o, 'T-F5-r', 'T-F5-0', 5, 'test')"""),
        {"o": oid},
    )
    assert _v(tx, oid).revenue_net == D("0.00")


@pytest.mark.parametrize("status,fulfillment", [("CANCELLED", "NEW"), ("READY_FOR_PROCESSING", "CANCELLED")])
def test_anulowane_i_oplacone_anulowane_sa_pomijane(tx, status, fulfillment):
    oid = _order(
        tx, "T-F6", 123.00, [("Test F", 1, 123.00, 50.00, "t_f")], status=status, fulfillment=fulfillment
    )
    assert _v(tx, oid) is None


def test_strata(tx):
    oid = _order(tx, "T-F7", 61.50, [("Test G", 1, 61.50, 80.00, "t_g")], fee=6.15)
    assert _v(tx, oid).profit_net == D("-35.00")


def test_historia_kosztow_wedlug_daty_sprzedazy(tx):
    old = _order(tx, "T-F8a", 123.00, [("Test H", 1, 123.00, 50.00, "t_h")], day="2026-01-10")
    new = _order(tx, "T-F8b", 123.00, [("Test H", 1, 123.00, 50.00, "t_h")], day="2026-05-10")
    tx.execute(text("INSERT INTO product_cost_history VALUES ('t_h', '2026-03-01', 70.00, 'faktury_pl')"))
    assert _v(tx, old).cogs_net == D("50.00")  # przed zmiana ceny zakupu
    assert _v(tx, new).cogs_net == D("70.00")  # po zmianie


def test_brak_kosztu_jest_oznaczony(tx):
    oid = _order(tx, "T-F9", 123.00, [("Test I", 1, 123.00, 50.00, "t_i")])
    tx.execute(text("DELETE FROM product_cost WHERE product_key = 'test i'"))
    assert _v(tx, oid).missing_cost_items == 1
