"""Dane demonstracyjne: fikcyjny sklep z trzema kanalami sprzedazy.

Pozwala uruchomic caly projekt (widoki SQL, testy, raport Power BI) bez kont
Allegro/Empik i bez prawdziwych danych sprzedazowych. Produkty, marki, ceny
i koszty sa zmyslone; rozklad w czasie (sezonowosc, Black Friday, start
kolejnych kanalow) przypomina prawdziwy sklep.

Uzycie (baza z docker compose, plik .env jak w README):
  python -m demo.load_demo --reset            # baza wskazana w .env
  python -m demo.load_demo --reset --db ecommerce_demo

--reset czysci tabele z danymi sprzedazy (NIE uzywaj na bazie z prawdziwymi
danymi). Skrypt sam tworzy schemat i widoki, jesli ich brakuje.
"""

import argparse
import json
import math
import os
import random
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from sqlalchemy import create_engine, text

from app.ai import title_quality as tq

ROOT = Path(__file__).resolve().parent.parent
SEED = 2026
START, END = date(2025, 1, 1), date(2026, 11, 30)

# grupa, nazwa oferty (fikcyjne marki), cena brutto, koszt netto, zrodlo kosztu,
# waga popularnosci, profil sezonowy
CATALOG = [
    (
        "booster",
        "VOLTIX Booster rozruchowy 12V 2000A powerbank 5w1 kable rozruchowe",
        229.0,
        112.0,
        "faktury_aliexpress",
        10,
        "winter",
    ),
    (
        "booster",
        "Urządzenie rozruchowe VOLTIX 2000A 12V jump starter + ładowarka",
        239.0,
        112.0,
        "faktury_aliexpress",
        6,
        "winter",
    ),
    (
        "odkurzacz_v7",
        "Cleanora V7 Odkurzacz pionowy bezprzewodowy 500W 50000Pa 60min HEPA",
        449.0,
        255.0,
        "faktury_aliexpress",
        7,
        "flat",
    ),
    (
        "odkurzacz_v11",
        "Cleanora V11 Odkurzacz pionowy bezprzewodowy 650W zestaw 2 baterie",
        599.0,
        330.0,
        "faktury_aliexpress",
        8,
        "flat",
    ),
    (
        "odkurzacz_x11",
        "Cleanora X11 odkurzacz pionowy 550W 55000Pa 3x filtr HEPA LED turbo",
        499.0,
        300.0,
        "faktury_aliexpress",
        6,
        "flat",
    ),
    (
        "mop_m3",
        "Cleanora M3 Odkurzacz myjący 2w1 mokro/sucho bezprzewodowy 55 min HEPA",
        699.0,
        520.0,
        "faktury_pl",
        4,
        "spring",
    ),
    (
        "bateria_v7",
        "Bateria do odkurzacza Cleanora V7 2500mAh oryginalny akumulator",
        129.0,
        45.0,
        "faktury_aliexpress",
        3,
        "flat",
    ),
    (
        "bateria_x11",
        "BATERIA ODKURZACZA Cleanora X11 21.6V 2500mAh ORYGINALNY AKUMULATOR",
        139.0,
        48.0,
        "faktury_aliexpress",
        2,
        "flat",
    ),
    (
        "projektor",
        "Projektor Lumio L18 Full HD 4K Android TV WiFi Bluetooth 650 ANSI",
        499.0,
        230.0,
        "faktury_aliexpress",
        7,
        "winter",
    ),
    (
        "projektor_mini",
        "Mini projektor Lumio P3 przenośny 720p WiFi aplikacje obrotowy",
        249.0,
        150.0,
        "faktury_aliexpress",
        4,
        "winter",
    ),
    (
        "frytkownica",
        "Frytkownica beztłuszczowa Crispa 6L 1700W air fryer 8 programów",
        329.0,
        245.0,
        "faktury_pl",
        4,
        "winter",
    ),
    (
        "papier_fryer",
        "Papier do frytkownicy beztłuszczowej Crispa 100 szt. okrągły",
        19.9,
        0.0,
        "break_even",
        3,
        "winter",
    ),
    (
        "basen",
        "Basen ogrodowy rozporowy Aquara 366x76 cm z pompą filtrującą",
        499.0,
        330.0,
        "deklaracja",
        3,
        "summer",
    ),
    (
        "pilarka",
        "Pilarka łańcuchowa akumulatorowa Forsta 20V akumulator ładowarka",
        359.0,
        255.0,
        "szacunek_z_faktur",
        2,
        "spring",
    ),
    (
        "fotel",
        "Fotel gamingowy Ergoseat ergonomiczny podłokietniki regulowany",
        699.0,
        515.0,
        "deklaracja",
        1,
        "flat",
    ),
]
SPECS = {  # do premii za nowe frazy w ocenie tytulow (demo)
    "booster": "Cechy: 12V, 2000A, 5w1, funkcja powerbanku\nW zestawie: kable rozruchowe, ładowarka, etui",
    "projektor": "Cechy: 1080p, 4K, 650 ANSI, Android TV, WiFi, Bluetooth, głośnik",
    "odkurzacz_v7": "Cechy: 500W, 50000Pa, 60 min, 2x filtr HEPA, LED, tryb ręczny",
}
SEASON = {
    "flat": [1.0] * 12,
    "winter": [1.2, 0.9, 0.8, 0.7, 0.6, 0.6, 0.6, 0.7, 0.9, 1.2, 1.6, 1.5],
    "summer": [0.1, 0.1, 0.3, 0.8, 1.8, 2.6, 2.6, 1.2, 0.3, 0.1, 0.1, 0.1],
    "spring": [0.5, 0.6, 1.2, 1.6, 1.5, 1.2, 1.0, 0.9, 0.9, 0.8, 0.8, 0.6],
}
# kanal: (start sprzedazy, zamowien dziennie na starcie, wzrost miesieczny)
CHANNELS = {
    1: (date(2025, 1, 1), 3.2, 0.000),
    2: (date(2025, 6, 15), 0.8, 0.060),
    3: (date(2025, 7, 8), 0.5, 0.045),
}
BLACK_FRIDAY = {date(2025, 11, 28), date(2026, 11, 27)}

FEE_TYPES = [
    ("SUC", "Prowizja od sprzedaży", "commission"),
    ("DPB", "Opłata za dostawę Allegro", "shipping"),
    ("NSP", "Opłata za wyróżnienie", "promotion"),
    ("REF", "Zwrot kosztów", "refund"),
    ("EMPIK_COM", "Prowizja Empik Marketplace", "commission"),
]
SQL_FILES = [
    "sql/02_fee_groups.sql",
    "sql/08_etl_run_details.sql",
    "sql/09_returns_costs.sql",
    "sql/03_profit.sql",
    "sql/04_ai.sql",
    "sql/07_ai_quality.sql",
    "sql/05_item_profit.sql",
]


def engine_from_env(db=None):
    from dotenv import load_dotenv

    load_dotenv()
    url = (
        f"postgresql+psycopg2://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}"
        f"@{os.getenv('DB_HOST', 'localhost')}:{os.getenv('DB_PORT', '5432')}"
        f"/{db or os.getenv('DB_NAME')}"
    )
    return create_engine(url, future=True)


def ensure_database(db):
    """Tworzy baze demo, jesli nie istnieje (laczy sie z baza 'postgres')."""
    admin = engine_from_env("postgres").execution_options(isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        if not c.execute(text("SELECT 1 FROM pg_database WHERE datname = :d"), {"d": db}).scalar():
            c.execute(text(f'CREATE DATABASE "{db}"'))
            print(f"Utworzono baze {db}")


def run_sql_file(conn, path):
    # pliki z kilkoma poleceniami - psycopg2 wykonuje je w jednym wywolaniu
    conn.exec_driver_sql((ROOT / path).read_text(encoding="utf-8"))


def ensure_schema(conn):
    exists = conn.execute(text("SELECT to_regclass('public.customer_order')")).scalar()
    if not exists:
        run_sql_file(conn, "sql/init/01_schema.sql")
        print("Utworzono schemat (sql/init/01_schema.sql)")


def reset(conn):
    conn.execute(
        text("""
        TRUNCATE ai_content, fee, order_item, customer_order, offer,
                 product_cost, etl_run, channel_credential RESTART IDENTITY CASCADE
    """)
    )


def daily_rate(ch, day):
    start, base, growth = CHANNELS[ch]
    if day < start:
        return 0.0
    months = (day.year - start.year) * 12 + day.month - start.month
    rate = base * (1 + growth) ** months
    month_factor = [1.0, 0.85, 0.95, 0.95, 1.0, 1.0, 1.0, 1.05, 1.0, 1.1, 1.45, 1.25][day.month - 1]
    rate *= month_factor * (1.15 if day.weekday() in (0, 6) else 0.95)
    if day in BLACK_FRIDAY or day - timedelta(days=3) in BLACK_FRIDAY:
        rate *= 2.5
    return rate


def poisson(rng, lam):
    # algorytm Knutha (male lambdy)
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= L:
            return k
        k += 1


def pick_product(rng, month):
    weights = [w * SEASON[s][month - 1] for *_, w, s in CATALOG]
    return rng.choices(CATALOG, weights=weights)[0]


def generate(conn):
    rng = random.Random(SEED)
    conn.execute(
        text("""
        INSERT INTO fee_type (type_id, name, fee_group) VALUES (:i, :n, :g)
        ON CONFLICT (type_id) DO UPDATE SET name = EXCLUDED.name, fee_group = EXCLUDED.fee_group
    """),
        [{"i": i, "n": n, "g": g} for i, n, g in FEE_TYPES],
    )

    # koszty produktow (break_even = srednia cena netto)
    conn.execute(
        text("""
        INSERT INTO product_cost (product_key, unit_cost_net, product_group, cost_source)
        VALUES (:k, :c, :g, :s)
    """),
        [
            {
                "k": name.lower().strip(),
                "g": g,
                "s": src,
                "c": round(price / 1.23, 2) if src == "break_even" else cost,
            }
            for g, name, price, cost, src, *_ in CATALOG
        ],
    )

    # oferty na kontach Allegro
    offer_rows = []
    for ch in (1, 2):
        for n, (_g, name, price, *_rest) in enumerate(CATALOG):
            offer_rows.append({"ch": ch, "ext": f"DEMO-{ch}-{n:03d}", "t": name, "p": price, "st": "ACTIVE"})
    conn.execute(
        text("""
        INSERT INTO offer (channel_id, external_id, title, price, status, updated_at)
        VALUES (:ch, :ext, :t, :p, :st, now())
    """),
        offer_rows,
    )
    offer_id = {
        (r[0], r[1]): r[2] for r in conn.execute(text("SELECT channel_id, title, offer_id FROM offer"))
    }

    orders = items = fees = 0
    day = START
    while day <= END:
        for ch in CHANNELS:
            for k in range(poisson(rng, daily_rate(ch, day))):
                ts = datetime.combine(day, time(rng.randint(7, 22), rng.randint(0, 59)), tzinfo=UTC)
                lines = []
                for _ in range(1 if rng.random() < 0.88 else 2):
                    g, name, price, *_ = pick_product(rng, day.month)
                    disc = 1 - rng.choice([0, 0, 0, 0.05, 0.1]) if ch != 3 else 1.04
                    lines.append((name, 2 if rng.random() < 0.06 else 1, round(price * disc, 2)))
                goods = sum(q * p for _, q, p in lines)
                ship = 0.0 if goods >= 150 or ch == 3 else 12.99
                status = "CANCELLED" if rng.random() < 0.025 else "READY_FOR_PROCESSING"
                if ch == 3:
                    status = "CANCELED" if status == "CANCELLED" else "SHIPPED"
                ext = f"DEMO-{ch}-{day:%Y%m%d}-{k:03d}"
                oid = conn.execute(
                    text("""
                    INSERT INTO customer_order (channel_id, external_id, ordered_at, status,
                        total_amount, shipping_cost, raw_payload)
                    VALUES (:ch, :ext, :at, :st, :tot, :sh, CAST(:raw AS jsonb))
                    RETURNING order_id
                """),
                    {
                        "ch": ch,
                        "ext": ext,
                        "at": ts,
                        "st": status,
                        "tot": round(goods + ship, 2),
                        "sh": ship,
                        "raw": json.dumps({"id": ext, "source": "demo"}),
                    },
                ).scalar()
                orders += 1
                conn.execute(
                    text("""
                    INSERT INTO order_item (order_id, offer_id, offer_external_id, name,
                                            quantity, unit_price)
                    VALUES (:o, :of, :oe, :n, :q, :p)
                """),
                    [
                        {"o": oid, "of": offer_id.get((ch, n)), "oe": None, "n": n, "q": q, "p": p}
                        for n, q, p in lines
                    ],
                )
                items += len(lines)
                if status in ("CANCELLED", "CANCELED"):
                    continue
                total = goods + ship
                if ch == 3:
                    f = [("EMPIK_COM", -round(total * rng.uniform(0.12, 0.15), 2))]
                else:
                    f = [("SUC", -round(total * rng.uniform(0.085, 0.11), 2))]
                    if ship or rng.random() < 0.6:
                        f.append(("DPB", -round(rng.uniform(6.5, 13.5), 2)))
                    if rng.random() < 0.05:
                        f.append(("NSP", -round(rng.uniform(3, 9), 2)))
                    if rng.random() < 0.01:
                        f.append(("REF", round(abs(f[0][1]), 2)))
                conn.execute(
                    text("""
                    INSERT INTO fee (channel_id, order_id, external_id, fee_type, amount,
                                     booked_at, raw_payload)
                    VALUES (:ch, :o, :ext, :t, :a, :at, CAST(:raw AS jsonb))
                """),
                    [
                        {
                            "ch": ch,
                            "o": oid,
                            "ext": f"{ext}-{t}-{i}",
                            "t": t,
                            "a": a,
                            "at": ts + timedelta(hours=2),
                            "raw": json.dumps({"order": {"id": ext}, "source": "demo"}),
                        }
                        for i, (t, a) in enumerate(f)
                    ],
                )
                fees += len(f)
        day += timedelta(days=1)

    # rejestr przebiegow ETL
    for ch, ent in [
        (1, "orders"),
        (1, "fees"),
        (1, "offers"),
        (2, "orders"),
        (2, "fees"),
        (2, "offers"),
        (3, "orders"),
    ]:
        conn.execute(
            text("""
            INSERT INTO etl_run (channel_id, entity, started_at, finished_at, rows_loaded, status)
            VALUES (:ch, :e, now() - interval '5 min', now(), 0, 'ok')
        """),
            {"ch": ch, "e": ent},
        )

    demo_ai(conn)
    return orders, items, fees


def demo_ai(conn):
    """Przykladowe tytuly (bez wywolan AI): wersja 'skracajaca' i 'v4' z ocena."""
    rows = []
    for g, name, *_ in CATALOG:
        spec = SPECS.get(g, "")
        words = name.split()
        short = " ".join(words[: max(4, len(words) - 3)])  # gubi koncowe frazy
        sentence = " ".join(
            w if any(c.isdigit() for c in w) or not w.isupper() else w.capitalize() for w in words
        )  # bez wielkich liter
        for pv, gen in (("title_v3", short), ("title_v4", sentence)):
            s, o = tq.score_title(gen, name, spec), tq.score_title(name, name, spec)
            st = "keywords_lost" if s.missing else "ok" if s.score >= o.score else "original_better"
            rows.append(
                {
                    "ch": 1,
                    "orig": name,
                    "gen": gen,
                    "cc": len(gen),
                    "pv": pv,
                    "st": st,
                    "qs": s.score,
                    "os": o.score,
                    "kc": s.coverage,
                }
            )
    conn.execute(
        text("""
        INSERT INTO ai_content (channel_id, content_type, original_text, generated_text,
            char_count, attempts, model, prompt_version, status, tokens_in, tokens_out,
            quality_score, original_score, keyword_coverage)
        VALUES (:ch, 'title', :orig, :gen, :cc, 1, 'demo', :pv, :st, 0, 0, :qs, :os, :kc)
    """),
        rows,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", help="nazwa bazy (domyslnie DB_NAME z .env)")
    ap.add_argument("--reset", action="store_true", help="wyczysc dane sprzedazy przed zaladowaniem demo")
    args = ap.parse_args()
    if args.db:
        ensure_database(args.db)
    engine = engine_from_env(args.db)
    with engine.begin() as conn:
        ensure_schema(conn)
        n = conn.execute(text("SELECT count(*) FROM customer_order")).scalar()
        if n and not args.reset:
            raise SystemExit(f"Baza ma juz {n} zamowien. Uzyj --reset albo innej bazy (--db).")
        if args.reset:
            reset(conn)
        for f in SQL_FILES:
            run_sql_file(conn, f)
        o, i, f = generate(conn)
        r = conn.execute(
            text("""
            SELECT round(sum(revenue_net)), round(sum(profit_net)),
                   round(100 * sum(profit_net) / sum(revenue_net), 1)
            FROM v_order_profit""")
        ).one()
    print(
        f"Demo: {o} zamowien, {i} pozycji, {f} oplat. "
        f"Przychod netto {r[0]} zl, zysk {r[1]} zl, marza {r[2]}%."
    )


if __name__ == "__main__":
    main()
