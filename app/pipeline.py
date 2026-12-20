"""Caly potok synchronizacji w jednej funkcji.

Kolejnosc: konfiguracja -> dla kazdego kanalu: zamowienia, oplaty, oferty, zwroty
(kazdy krok z blokada i wpisem w etl_run) -> koszty zakupu -> kontrole.
Blad jednego kanalu nie zatrzymuje pozostalych; wynik zwraca liste krokow
z ich statusem, a CLI konczy sie kodem 1, jesli ktorykolwiek krok sie nie udal.
Generowanie tresci AI jest osobnym poleceniem (nie jest czescia synchronizacji).
"""

import logging
from dataclasses import dataclass

from sqlalchemy import text

from app.config import require
from app.db import get_engine

log = logging.getLogger(__name__)


@dataclass
class StepResult:
    step: str
    channel_id: int | None
    ok: bool
    detail: str = ""


def channels(engine, platform: str | None = None) -> list[tuple[int, str]]:
    sql = "SELECT channel_id, platform FROM channel WHERE is_active"
    params = {}
    if platform:
        sql += " AND platform = :p"
        params["p"] = platform
    with engine.connect() as c:
        return [(r[0], r[1]) for r in c.execute(text(sql + " ORDER BY channel_id"), params)]


def _step(name: str, channel_id: int | None, fn, *args) -> StepResult:
    try:
        r = fn(*args)
        detail = f"odczytane {r.read}, nowe {r.inserted}, zmienione {r.updated}" if r is not None else ""
        return StepResult(name, channel_id, True, detail)
    except Exception as e:  # zapisane juz w etl_run; tu tylko raport
        log.error("Krok %s (kanal %s) nieudany: %s", name, channel_id, e)
        return StepResult(name, channel_id, False, f"{getattr(e, 'code', e.__class__.__name__)}: {e}")


def sync(source: str = "all", with_costs: bool = True) -> list[StepResult]:
    from app.etl import empik_orders, fees, offers, orders, returns

    require("db")
    engine = get_engine()
    results: list[StepResult] = []

    if source in ("all", "allegro"):
        require("allegro")
        for ch, _ in channels(engine, "allegro"):
            results.append(_step("orders", ch, orders.run, ch))
            results.append(_step("fees", ch, fees.run, ch))
            results.append(_step("offers", ch, offers.run, ch))
            results.append(_step("returns", ch, returns.run, ch))

    if source in ("all", "empik"):
        require("empik")
        for ch, _ in channels(engine, "empik"):
            results.append(_step("orders", ch, empik_orders.run, ch))

    if with_costs:
        results.append(costs())
    return results


def costs() -> StepResult:
    from app.costs import assign_costs

    try:
        assign_costs.run()
        return StepResult("costs", None, True)
    except Exception as e:
        log.error("Przypisanie kosztow nieudane: %s", e)
        return StepResult("costs", None, False, str(e))
