"""Testy CLI, potoku synchronizacji, kontroli danych i konfiguracji."""

import logging

import pytest
from sqlalchemy import text

from app import cli, config, pipeline
from app.etl.runner import RunStats
from app.exceptions import ApiError, ConfigError


def test_require_podaje_liste_brakow(monkeypatch):
    monkeypatch.delenv("EMPIK_API_KEY", raising=False)
    with pytest.raises(ConfigError) as e:
        config.require("empik")
    assert "EMPIK_API_KEY" in str(e.value)


def test_logi_nie_zawieraja_tokenu(caplog):
    from app.logging_config import RedactFilter

    log = logging.getLogger("test")
    caplog.handler.addFilter(RedactFilter())
    with caplog.at_level(logging.INFO):
        log.info("naglowek Authorization: Bearer %s", "TAJNYTOKEN123")
    assert "TAJNYTOKEN123" not in caplog.text


def test_validate_na_bazie(engine, capsys):
    code = cli.main(["validate"])
    out = capsys.readouterr().out
    assert "zysk_pozycje_vs_zamowienia" in out
    assert code in (0, 1)  # 1 tylko gdy ktoras kontrola wykryje problem


def test_kontrola_zysku_pozycje_rowne_zamowieniom(engine):
    from app.checks import run_checks

    with engine.connect() as c:
        checks = {ch.name: ch for ch in run_checks(c)}
    assert checks["zysk_pozycje_vs_zamowienia"].ok
    assert checks["dane_osobowe_email"].ok


def test_status(engine, capsys):
    assert cli.main(["status"]) == 0
    assert "Ostatnia sprzedaz" in capsys.readouterr().out


def test_sync_blad_jednego_kanalu_nie_zatrzymuje_reszty(engine, monkeypatch, capsys):
    from app.etl import empik_orders, fees, offers, orders, returns

    monkeypatch.setattr(pipeline, "require", lambda *g: None)
    monkeypatch.setattr(pipeline, "get_engine", lambda: engine)

    def boom(ch, *a):
        raise ApiError(503, "/order/checkout-forms")

    ok = lambda ch, *a: RunStats(1, ch, "x", read=2, inserted=1, updated=1)  # noqa: E731
    monkeypatch.setattr(orders, "run", boom)
    monkeypatch.setattr(fees, "run", ok)
    monkeypatch.setattr(offers, "run", ok)
    monkeypatch.setattr(empik_orders, "run", ok)
    monkeypatch.setattr(returns, "run", ok)

    results = pipeline.sync("all", with_costs=False)
    steps = [(r.step, r.ok) for r in results]
    assert ("orders", False) in steps and ("fees", True) in steps
    assert sum(1 for r in results if r.ok) >= 3

    monkeypatch.setattr(pipeline, "sync", lambda *a, **k: results)
    assert cli.main(["sync", "--all", "--no-costs"]) == 1
    assert "BLAD" in capsys.readouterr().out


def test_oplaty_nowe_i_zaktualizowane(engine, monkeypatch):
    from app.etl import fees

    entries = [
        {
            "id": f"TEST-FEE-{i}",
            "type": {"id": "SUC"},
            "value": {"amount": "-1.23"},
            "occurredAt": "2026-06-01T10:00:00Z",
            "order": {"id": "nie-ma"},
        }
        for i in range(3)
    ]
    monkeypatch.setattr(fees, "get_access_token", lambda ch: "t")
    monkeypatch.setattr(fees, "get_engine", lambda: engine)
    monkeypatch.setattr(fees, "fetch_entries", lambda *a: iter(entries))
    with engine.connect() as c:
        max_run = c.execute(text("SELECT coalesce(max(run_id),0) FROM etl_run")).scalar()
    try:
        r1 = fees.run(1)
        r2 = fees.run(1)
        assert (r1.inserted, r1.updated) == (3, 0)
        assert (r2.inserted, r2.updated) == (0, 3)
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM fee WHERE external_id LIKE 'TEST-FEE-%'"))
            c.execute(text("DELETE FROM etl_run WHERE run_id > :m"), {"m": max_run})
