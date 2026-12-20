"""Testy na bazie danych (kontener thesis_db musi dzialac).

Testy nie zmieniaja danych: zapisy testowe sa wycofywane (ROLLBACK).
Uruchomienie: python -m pytest tests/test_baza.py -v
"""

from collections import defaultdict
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.etl import empik_orders, orders

CANCELLED = ("CANCELLED", "CANCELED", "REFUSED")
VAT = Decimal("1.23")
GR = Decimal("0.01")


def q(conn, sql, **params):
    return conn.execute(text(sql), params)


# ---------- WF-7: wyliczanie zysku ----------


def test_wf7_zysk_pozycji_rowny_zyskowi_zamowien(engine):
    """Suma zysku z v_item_profit = suma z v_order_profit (roznica tylko z zaokraglen)."""
    with engine.connect() as c:
        z_poz, n_poz = q(c, "SELECT sum(profit_net), count(*) FROM v_item_profit").one()
        z_zam = q(
            c,
            """
            SELECT sum(v.profit_net) FROM v_order_profit v
            WHERE EXISTS (SELECT 1 FROM order_item oi WHERE oi.order_id = v.order_id)
        """,
        ).scalar()
    tolerancja = GR * n_poz  # najwyzej 1 grosz zaokraglenia na pozycje
    assert abs(z_poz - z_zam) <= tolerancja, (z_poz, z_zam)


def test_wf7_widok_zgodny_z_niezaleznym_przeliczeniem(engine):
    """Zysk kazdego zamowienia przeliczony w Pythonie z tabel zrodlowych = wartosc z v_order_profit.

    przychod = (wartosc zamowienia - wartosc zwroconych sztuk) / 1,23
    koszt    = koszt zakupu sprzedanych sztuk - koszt zwroconych sztuk
               (koszt z historii kosztow, jesli jest wpis na dzien sprzedazy)
    oplaty   = oplaty zamowieniowe / 1,23 ; zysk = przychod - koszt - oplaty (z zaokraglonych skladnikow)
    Pomijane: anulowane oraz oplacone zamowienia anulowane przez sprzedawce.
    """
    with engine.connect() as c:
        zam = q(
            c,
            """SELECT order_id, total_amount, status,
                      coalesce(raw_payload->'fulfillment'->>'status', '') AS fs,
                      (ordered_at AT TIME ZONE 'Europe/Warsaw')::date AS d
               FROM customer_order""",
        ).all()
        historia = defaultdict(list)
        for g, od, u in q(c, "SELECT product_group, valid_from, unit_cost_net FROM product_cost_history"):
            historia[g].append((od, u))
        zwroty = defaultdict(int)
        for oid, off, n in q(
            c, "SELECT order_id, offer_external_id, sum(quantity) FROM order_return GROUP BY 1, 2"
        ):
            zwroty[(oid, off)] = n
        daty = {r.order_id: r.d for r in zam}
        koszt, wart_zwr, koszt_zwr = defaultdict(Decimal), defaultdict(Decimal), defaultdict(Decimal)
        for oid, off, qty, price, unit, grp in q(
            c,
            """
                SELECT oi.order_id, oi.offer_external_id, oi.quantity, oi.unit_price,
                       pc.unit_cost_net, pc.product_group
                FROM order_item oi
                JOIN product_cost pc ON pc.product_key = lower(trim(oi.name))""",
        ):
            wpisy = sorted(h for h in historia.get(grp, []) if h[0] <= daty[oid])
            if wpisy:
                unit = wpisy[-1][1]
            ret = min(zwroty.get((oid, off), 0), qty)
            koszt[oid] += qty * unit
            koszt_zwr[oid] += ret * unit
            wart_zwr[oid] += ret * price
        oplaty = defaultdict(Decimal)
        for oid, amt in q(
            c,
            """
                SELECT f.order_id, f.amount FROM fee f
                JOIN fee_type t ON t.type_id = f.fee_type
                WHERE t.fee_group IN ('commission', 'shipping', 'refund', 'invoice_estimate')
                  AND f.order_id IS NOT NULL""",
        ):
            oplaty[oid] += amt
        widok = dict(q(c, "SELECT order_id, profit_net FROM v_order_profit").all())

    rozne = []
    for oid, total, status, fs, _d in zam:
        if status in CANCELLED or fs == "CANCELLED":
            assert oid not in widok, f"anulowane zamowienie {oid} w widoku"
            continue
        przychod = ((total - wart_zwr[oid]) / VAT).quantize(GR)
        k = (koszt[oid] - koszt_zwr[oid]).quantize(GR)
        o = (-oplaty[oid] / VAT).quantize(GR)
        oczek = przychod - k - o
        if abs(oczek - widok[oid]) > GR:
            rozne.append((oid, oczek, widok[oid]))
    assert not rozne, f"{len(rozne)} zamowien rozni sie, np. {rozne[:5]}"


# ---------- WF-6: przypisanie kosztow zakupu ----------


def test_wf6_kazda_sprzedana_pozycja_ma_koszt(engine):
    with engine.connect() as c:
        brak = (
            q(
                c,
                """
            SELECT DISTINCT oi.name
            FROM order_item oi
            JOIN customer_order co ON co.order_id = oi.order_id
            LEFT JOIN product_cost pc ON pc.product_key = lower(trim(oi.name))
            WHERE co.status NOT IN :anul AND pc.product_key IS NULL
        """.replace(":anul", str(CANCELLED)),
            )
            .scalars()
            .all()
        )
    assert not brak, f"{len(brak)} produktow bez kosztu: {brak[:10]}"


def test_wf6_koszty_dodatnie_i_ze_znanego_zrodla(engine):
    with engine.connect() as c:
        zle = q(
            c,
            """
            SELECT product_key, unit_cost_net, cost_source FROM product_cost
            WHERE unit_cost_net <= 0 OR cost_source IS NULL
               OR cost_source NOT IN ('faktury_aliexpress', 'faktury_pl',
                   'szacunek_z_faktur', 'deklaracja', 'break_even')
        """,
        ).all()
    assert not zle, zle[:10]


# ---------- WF-3: oplaty Allegro ----------


def test_wf3_kazdy_typ_oplaty_ma_grupe(engine):
    """Typ oplaty bez grupy bylby po cichu pominiety w zysku."""
    with engine.connect() as c:
        bez = q(
            c,
            """
            SELECT f.fee_type, count(*), sum(f.amount)
            FROM fee f LEFT JOIN fee_type t ON t.type_id = f.fee_type
            WHERE t.fee_group IS NULL
            GROUP BY f.fee_type ORDER BY 3
        """,
        ).all()
    assert not bez, f"typy oplat bez grupy (typ, liczba, suma): {bez}"


def test_wf3_oplaty_od_sprzedazy_przypisane_do_zamowien(engine):
    """Kazda oplata, ktorej zamowienie jest w bazie, jest z nim polaczona.

    Oplaty do zamowien spoza okresu danych (np. dostawa zaksiegowana po
    7.11.2025 do zamowienia sprzed tej daty) nie maja zamowienia w bazie -
    to znane ograniczenie, test tylko je raportuje."""
    with engine.connect() as c:
        niepolaczone = q(
            c,
            """
            SELECT count(*) FROM fee f
            JOIN customer_order co ON co.channel_id = f.channel_id
                                  AND co.external_id = f.raw_payload -> 'order' ->> 'id'
            WHERE f.order_id IS NULL
        """,
        ).scalar()
        poza, suma = q(
            c,
            """
            SELECT count(*), coalesce(sum(f.amount), 0) FROM fee f
            JOIN fee_type t ON t.type_id = f.fee_type
            WHERE t.fee_group IN ('commission', 'shipping') AND f.order_id IS NULL
        """,
        ).one()
    print(f"\nOplaty od sprzedazy bez zamowienia w bazie (poza okresem danych): {poza}, suma {suma} zl")
    assert niepolaczone == 0, f"{niepolaczone} oplat nie polaczonych z zamowieniem z bazy"


# ---------- WN-3: brak danych osobowych w bazie ----------


def test_wn3_brak_pol_z_danymi_osobowymi(engine):
    with engine.connect() as c:
        n = q(
            c,
            """
            SELECT count(*) FROM customer_order
            WHERE raw_payload ?| array['buyer', 'invoice', 'customer',
                     'customer_notification_email', 'billing_address',
                     'shipping_address']
               OR raw_payload -> 'delivery' ?| array['address', 'pickupPoint']
        """,
        ).scalar()
    assert n == 0, f"{n} zamowien z polami danych osobowych"


@pytest.mark.parametrize("tabela", ["customer_order", "fee"])
def test_wn3_brak_adresow_email(engine, tabela):
    with engine.connect() as c:
        n = q(
            c,
            f"""
            SELECT count(*) FROM {tabela}
            WHERE CAST(raw_payload AS text) ~* '[a-z0-9._+-]+@[a-z0-9.-]+[.][a-z]{{2,}}'
        """,
        ).scalar()
    assert n == 0, f"{n} wierszy w {tabela} z adresem e-mail"


# ---------- WN-4: idempotentnosc zapisu (upsert) ----------


def liczniki(conn):
    return q(
        conn,
        """
        SELECT (SELECT count(*) FROM customer_order),
               (SELECT count(*) FROM order_item),
               (SELECT count(*) FROM fee),
               (SELECT coalesce(sum(total_amount), 0) FROM customer_order)
    """,
    ).one()


def test_wn4_allegro_ponowny_zapis_nie_tworzy_duplikatow(tx):
    form = {
        "id": "TEST-ALLEGRO-WN4",
        "status": "READY_FOR_PROCESSING",
        "updatedAt": "2026-06-01T12:00:00.000Z",
        "buyer": {"email": "test@example.com"},
        "delivery": {"address": {"city": "Wroclaw"}, "cost": {"amount": "9.99"}},
        "summary": {"totalToPay": {"amount": "109.99", "currency": "PLN"}},
        "lineItems": [
            {
                "boughtAt": "2026-06-01T10:00:00.000Z",
                "quantity": 2,
                "price": {"amount": "50.00"},
                "offer": {"id": "1", "name": "Test A"},
            },
        ],
    }
    przed = liczniki(tx)
    orders.upsert_order(tx, 1, form)
    po_1 = liczniki(tx)
    orders.upsert_order(tx, 1, form)
    po_2 = liczniki(tx)
    assert po_1[0] == przed[0] + 1 and po_1[1] == przed[1] + 1
    assert po_2 == po_1
    raw = q(
        tx, "SELECT CAST(raw_payload AS text) FROM customer_order WHERE external_id = 'TEST-ALLEGRO-WN4'"
    ).scalar()
    assert "test@example.com" not in raw and "Wroclaw" not in raw


def test_wn4_empik_ponowny_zapis_nie_tworzy_duplikatow(tx):
    order = {
        "order_id": "TEST-EMPIK-WN4",
        "created_date": "2026-06-01T10:00:00Z",
        "order_state": "SHIPPED",
        "total_price": 100.0,
        "shipping_price": 0,
        "customer": {"firstname": "Test"},
        "total_commission": 12.5,
        "order_lines": [{"quantity": 2, "price_unit": 50.0, "product_title": "Test B", "offer_sku": "SKU-1"}],
    }
    empik_orders.ensure_fee_type(tx)
    przed = liczniki(tx)
    empik_orders.upsert_order(tx, 3, order)
    po_1 = liczniki(tx)
    empik_orders.upsert_order(tx, 3, order)
    po_2 = liczniki(tx)
    assert po_1[:3] == (przed[0] + 1, przed[1] + 1, przed[2] + 1)
    assert po_2 == po_1


# ---------- WF-13: rejestr przebiegow ETL ----------


def test_wf13_ostatnie_przebiegi_etl_zakonczone_ok(engine):
    with engine.connect() as c:
        zle = q(
            c,
            """
            SELECT DISTINCT ON (channel_id, entity)
                   channel_id, entity, status, started_at
            FROM etl_run
            WHERE entity IN ('orders', 'fees', 'offers')
            ORDER BY channel_id, entity, started_at DESC
        """,
        ).all()
    bledy = [r for r in zle if r.status != "ok"]
    assert zle and not bledy, bledy
