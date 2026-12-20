"""Wspolna obsluga przebiegu ETL (rejestr etl_run).

Uzycie w module ETL:

    with etl_run(engine, channel_id, "orders", window_from=since) as run:
        with engine.begin() as c:
            for rec in fetch(...):
                run.read += 1
                if upsert(c, rec): run.inserted += 1
                else: run.updated += 1

Co zapewnia:
- blokada (pg_try_advisory_lock): drugi proces z tym samym kanalem i encja
  konczy sie od razu bledem EtlLockedError, zamiast pobierac rownolegle,
- wpis 'running' przed startem, potem 'ok' albo 'error' z bezpiecznym
  kodem bledu i liczbami rekordow,
- punkt przyrostowy (last_ok_start) liczony tylko z udanych przebiegow,
  wiec przebieg przerwany bledem nie przesuwa daty startu kolejnego.
"""

import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.exceptions import EtlLockedError, ThesisError
from app.http import CountingRetry
from app.logging_config import redact

log = logging.getLogger(__name__)


@dataclass
class RunStats:
    run_id: int
    channel_id: int
    entity: str
    read: int = 0
    inserted: int = 0
    updated: int = 0
    started: float = field(default_factory=time.monotonic)

    @property
    def loaded(self) -> int:
        return self.inserted + self.updated


def last_ok_start(conn, channel_id: int, entity: str) -> datetime | None:
    """Poczatek ostatniego UDANEGO przebiegu = punkt startu pobierania przyrostowego."""
    return conn.execute(
        text("""
        SELECT max(started_at) FROM etl_run
        WHERE channel_id = :ch AND entity = :ent AND status = 'ok'
    """),
        {"ch": channel_id, "ent": entity},
    ).scalar()


def _lock_key(channel_id: int, entity: str) -> str:
    # wspolny klucz dla zamowien Allegro (orders) i ich doladowania (orders_backfill)
    base = entity.split("_")[0]
    return f"etl:{channel_id}:{base}"


def _safe_error(e: BaseException) -> tuple[str, str]:
    code = e.code if isinstance(e, ThesisError) else e.__class__.__name__
    return code, redact(str(e))[:500]


@contextmanager
def etl_run(engine: Engine, channel_id: int, entity: str, window_from: datetime | None = None):
    lock_conn = engine.connect()
    key = _lock_key(channel_id, entity)
    got = lock_conn.execute(text("SELECT pg_try_advisory_lock(hashtext(:k))"), {"k": key}).scalar()
    lock_conn.commit()
    if not got:
        lock_conn.close()
        raise EtlLockedError(f"Przebieg {key} juz trwa w innym procesie")

    retries_before = CountingRetry.count
    try:
        with engine.begin() as c:
            run_id = c.execute(
                text("""
                INSERT INTO etl_run (channel_id, entity, status, window_from)
                VALUES (:ch, :ent, 'running', :wf) RETURNING run_id
            """),
                {"ch": channel_id, "ent": entity, "wf": window_from},
            ).scalar()
        stats = RunStats(int(run_id or 0), channel_id, entity)
        log.info("ETL start run_id=%s kanal=%s encja=%s od=%s", run_id, channel_id, entity, window_from)
        status, code, error = "ok", None, None
        try:
            yield stats
        except BaseException as e:
            status = "error"
            code, error = _safe_error(e)
            raise
        finally:
            secs = time.monotonic() - stats.started
            with engine.begin() as c:
                c.execute(
                    text("""
                    UPDATE etl_run SET finished_at = now(), status = :s,
                           rows_loaded = :n, rows_read = :rd,
                           rows_inserted = :ins, rows_updated = :upd,
                           retries = :rt, error_code = :ec, error = :e
                    WHERE run_id = :r
                """),
                    {
                        "s": status,
                        "n": stats.loaded,
                        "rd": stats.read,
                        "ins": stats.inserted,
                        "upd": stats.updated,
                        "rt": CountingRetry.count - retries_before,
                        "ec": code,
                        "e": error,
                        "r": run_id,
                    },
                )
            log.info(
                "ETL koniec run_id=%s status=%s odczytane=%s nowe=%s zmienione=%s czas=%.2fs%s",
                run_id,
                status,
                stats.read,
                stats.inserted,
                stats.updated,
                secs,
                f" blad={code}" if code else "",
            )
    finally:
        lock_conn.execute(text("SELECT pg_advisory_unlock(hashtext(:k))"), {"k": key})
        lock_conn.commit()
        lock_conn.close()
