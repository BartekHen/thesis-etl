"""Wersjonowane migracje bazy (polecenie `python -m app.cli init-db`).

Pliki SQL sa wykonywane w ustalonej kolejnosci, a kazdy wykonany plik jest
zapisywany w tabeli schema_migrations (nazwa + suma kontrolna).
- zwykla migracja wykonuje sie tylko raz,
- migracja "powtarzalna" (definicje widokow) wykonuje sie ponownie,
  gdy zmienila sie jej tresc - wystarczy poprawic plik SQL i uruchomic init-db.
Dziala na pustej bazie (budowa od zera) i na istniejacej (aktualizacja).
"""

import hashlib
import logging
from pathlib import Path

from sqlalchemy import text

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent

# (plik, powtarzalna)
MIGRATIONS = [
    ("sql/init/01_schema.sql", False),
    ("sql/02_fee_groups.sql", True),
    ("sql/04_ai.sql", False),
    ("sql/07_ai_quality.sql", False),
    ("sql/08_etl_run_details.sql", False),
    ("sql/09_returns_costs.sql", False),
    ("sql/03_profit.sql", True),
    ("sql/05_item_profit.sql", True),
    ("sql/06_usun_dane_osobowe.sql", True),
]


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()[:16]


def migrate(engine, dry_run: bool = False) -> list[str]:
    """Wykonuje brakujace migracje. Zwraca liste wykonanych plikow."""
    done = []
    with engine.begin() as c:
        c.execute(
            text("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                name       text PRIMARY KEY,
                checksum   text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )""")
        )
        applied = dict(c.execute(text("SELECT name, checksum FROM schema_migrations")).fetchall())
        schema_exists = c.execute(text("SELECT to_regclass('public.customer_order')")).scalar() is not None

    for name, repeatable in MIGRATIONS:
        path = ROOT / name
        if not path.exists():
            continue
        sql = path.read_text(encoding="utf-8")
        cs = _checksum(sql)
        if name in applied and (not repeatable or applied[name] == cs):
            continue
        if name.endswith("01_schema.sql") and schema_exists:
            # baza zalozona wczesniej przez docker-compose (sql/init) - tylko odnotuj
            run_sql = False
        else:
            run_sql = True
        if dry_run:
            done.append(name)
            continue
        with engine.begin() as c:
            if run_sql:
                c.exec_driver_sql(sql)
            c.execute(
                text("""
                INSERT INTO schema_migrations (name, checksum) VALUES (:n, :c)
                ON CONFLICT (name) DO UPDATE SET checksum = EXCLUDED.checksum, applied_at = now()
            """),
                {"n": name, "c": cs},
            )
        log.info("Migracja %s: %s", "wykonana" if run_sql else "odnotowana", name)
        done.append(name)
    return done
