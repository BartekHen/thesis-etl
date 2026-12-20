"""Jedno wejscie do calego systemu.

Przyklady (PowerShell, w folderze projektu, po aktywacji venv):
    python -m app.cli init-db                  # schemat, widoki, migracje
    python -m app.cli validate                 # konfiguracja + kontrole danych
    python -m app.cli sync --all               # wszystkie kanaly + koszty
    python -m app.cli sync --source allegro    # tylko Allegro
    python -m app.cli costs                    # przypisanie kosztow zakupu
    python -m app.cli status                   # ostatnie przebiegi ETL
    python -m app.cli ai titles --limit 20     # propozycje tytulow (Gemini)
    python -m app.cli demo                     # baza demonstracyjna bez kluczy API

Kod wyjscia: 0 = sukces, 1 = blad (np. dla Harmonogramu zadan Windows).
"""

import argparse
import sys

from sqlalchemy import text

from app.logging_config import setup_logging


def cmd_validate(_a) -> int:
    from app import config
    from app.checks import run_checks
    from app.db import get_engine

    bad = 0
    print("Konfiguracja (.env):")
    for group, lacking in config.report().items():
        state = "OK" if not lacking else "brak: " + ", ".join(lacking)
        print(f"  {group:8} {state}")
    if config.missing("db"):
        return 1
    print("Kontrole danych:")
    with get_engine().connect() as c:
        for ch in run_checks(c):
            bad += not ch.ok
            print(f"  [{'OK ' if ch.ok else 'BLAD'}] {ch.name:32} {ch.value:>10.2f}  {ch.note}")
    return 1 if bad else 0


def cmd_init_db(a) -> int:
    from app.db import get_engine
    from app.migrate import migrate

    done = migrate(get_engine(), dry_run=a.dry_run)
    print(
        ("Do wykonania: " if a.dry_run else "Wykonano: ")
        + (", ".join(done) if done else "nic - baza aktualna")
    )
    return 0


def cmd_sync(a) -> int:
    from app.pipeline import sync

    source = "all" if a.all or not a.source else a.source
    results = sync(source, with_costs=not a.no_costs)
    print("Wynik synchronizacji:")
    for r in results:
        ch = f"kanal {r.channel_id}" if r.channel_id else "wspolne"
        print(f"  [{'OK ' if r.ok else 'BLAD'}] {r.step:7} {ch:9} {r.detail}")
    return 0 if all(r.ok for r in results) else 1


def cmd_costs(_a) -> int:
    from app.pipeline import costs

    return 0 if costs().ok else 1


def cmd_status(a) -> int:
    from app.db import get_engine

    with get_engine().connect() as c:
        rows = c.execute(
            text("""
            SELECT DISTINCT ON (r.channel_id, r.entity)
                   r.channel_id, ch.platform || '/' || ch.account_name, r.entity,
                   r.status, r.started_at, r.finished_at, r.rows_loaded, r.error_code
            FROM etl_run r JOIN channel ch USING (channel_id)
            ORDER BY r.channel_id, r.entity, r.started_at DESC
        """)
        ).fetchall()
        last_sale = c.execute(text("SELECT max(ordered_at) FROM customer_order")).scalar()
    print(f"{'kanal':5} {'konto':22} {'encja':16} {'status':8} {'start':19} {'wiersze':>7} blad")
    for r in rows:
        start = r[4].strftime("%Y-%m-%d %H:%M:%S") if r[4] else ""
        print(f"{r[0]:<5} {r[1]:22} {r[2]:16} {r[3] or '':8} {start:19} {r[6] or 0:>7} {r[7] or ''}")
    print("Ostatnia sprzedaz w bazie:", last_sale)
    return 0


def cmd_ai(a) -> int:
    from app.config import require

    require("db", "ai")
    argv = ["--channel", str(a.channel), "--limit", str(a.limit)]
    if a.kind == "titles":
        from app.ai.titles import main
    elif a.kind == "descriptions":
        from app.ai.descriptions import main
    else:
        from app.ai.evaluate import main

        argv = ["--channel", str(a.channel)]
    main(argv)
    return 0


def cmd_demo(a) -> int:
    from demo import load_demo

    argv = ["--reset"] + (["--db", a.db] if a.db else [])
    sys.argv = ["load_demo", *argv]
    load_demo.main()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.cli", description="System analizy sprzedazy e-commerce")
    p.add_argument("--log-level", default=None, help="DEBUG, INFO, WARNING")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("validate", help="sprawdz .env i jakosc danych").set_defaults(fn=cmd_validate)

    i = sub.add_parser("init-db", help="utworz albo zaktualizuj schemat i widoki (migracje)")
    i.add_argument("--dry-run", action="store_true", help="tylko pokaz, co zostaloby wykonane")
    i.set_defaults(fn=cmd_init_db)

    s = sub.add_parser("sync", help="pobierz dane z platform")
    s.add_argument("--source", choices=["allegro", "empik"])
    s.add_argument("--all", action="store_true", help="wszystkie kanaly (domyslnie)")
    s.add_argument("--no-costs", action="store_true", help="bez przeliczenia kosztow")
    s.set_defaults(fn=cmd_sync)

    sub.add_parser("costs", help="przypisz koszty zakupu").set_defaults(fn=cmd_costs)
    sub.add_parser("status", help="ostatnie przebiegi ETL").set_defaults(fn=cmd_status)

    ai = sub.add_parser("ai", help="tresci GenAI")
    ai.add_argument("kind", choices=["titles", "descriptions", "evaluate"])
    ai.add_argument("--channel", type=int, default=1)
    ai.add_argument("--limit", type=int, default=20)
    ai.set_defaults(fn=cmd_ai)

    d = sub.add_parser("demo", help="zaladuj baze demonstracyjna (bez kluczy API)")
    d.add_argument("--db", help="nazwa bazy (domyslnie DB_NAME z .env)")
    d.set_defaults(fn=cmd_demo)
    return p


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    setup_logging(a.log_level)
    try:
        return a.fn(a)
    except Exception as e:
        code = getattr(e, "code", e.__class__.__name__)
        print(f"BLAD [{code}]: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
