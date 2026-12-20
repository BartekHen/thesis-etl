"""Kontrole jakosci danych po synchronizacji (polecenie `python -m app.cli validate`).

Kazda kontrola zwraca wartosc i informacje, czy wynik jest poprawny.
Te same liczby pokazuje strona "Jakosc danych" w raporcie Power BI.
"""

from dataclasses import dataclass

from sqlalchemy import text


@dataclass
class Check:
    name: str
    value: float
    ok: bool
    note: str = ""


QUERIES = {
    # suma zysku z widoku pozycji = suma z widoku zamowien (dopuszczalne grosze z zaokraglen)
    "zysk_pozycje_vs_zamowienia": (
        """SELECT abs((SELECT coalesce(sum(profit_net),0) FROM v_item_profit)
                    - (SELECT coalesce(sum(profit_net),0) FROM v_order_profit))""",
        lambda v: v <= 1.0,
        "roznica w zl (<= 1 zl)",
    ),
    "zamowienia_bez_kosztu": (
        "SELECT count(*) FROM v_order_profit WHERE missing_cost_items > 0",
        lambda v: v == 0,
        "zamowienia z pozycja bez kosztu zakupu",
    ),
    "zamowienia_bez_pozycji": (
        """SELECT count(*) FROM customer_order co
           WHERE NOT EXISTS (SELECT 1 FROM order_item oi WHERE oi.order_id = co.order_id)""",
        lambda v: v == 0,
        "zamowienia bez pozycji",
    ),
    "dane_osobowe_email": (
        r"""SELECT count(*) FROM customer_order
            WHERE raw_payload::text ~* '[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}'""",
        lambda v: v == 0,
        "zamowienia z adresem e-mail w raw_payload (WN-3)",
    ),
    "oplaty_bez_zamowienia": (
        """SELECT count(*) FROM fee f JOIN fee_type t ON t.type_id = f.fee_type
           WHERE f.order_id IS NULL AND t.fee_group IN ('commission','shipping','refund')""",
        lambda v: True,  # informacyjnie: oplaty za zamowienia spoza okresu pobrania
        "oplaty zamowieniowe niepowiazane z zamowieniem (informacyjnie)",
    ),
    "przebiegi_etl_z_bledem_7_dni": (
        "SELECT count(*) FROM etl_run WHERE status = 'error' AND started_at > now() - interval '7 days'",
        lambda v: v == 0,
        "nieudane przebiegi ETL w ostatnich 7 dniach",
    ),
    "przebiegi_etl_zawieszone": (
        "SELECT count(*) FROM etl_run WHERE status = 'running' AND started_at < now() - interval '1 hour'",
        lambda v: v == 0,
        "przebiegi 'running' starsze niz 1 h (przerwany proces)",
    ),
}


def run_checks(conn) -> list[Check]:
    out = []
    for name, (sql, is_ok, note) in QUERIES.items():
        v = float(conn.execute(text(sql)).scalar() or 0)
        out.append(Check(name, v, bool(is_ok(v)), note))
    return out
