"""Testy niezawodnosci: ponowienia HTTP, bledy API, maskowanie sekretow,
blokada ETL, rejestr etl_run i wznowienie po awarii (WN-4, WF-13).

Testy HTTP uruchamiaja maly lokalny serwer - nie potrzebuja internetu.
Testy z baza wymagaja PostgreSQL (np. bazy demo); bez bazy sa pomijane.
"""

import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlalchemy import text

from app import http
from app.exceptions import ApiError, AuthError, BadResponseError, EtlLockedError, NetworkError, RateLimitError
from app.logging_config import redact

# ---------------------------------------------------------------- serwer testowy


class Script:
    """Kolejka odpowiedzi serwera: (status, body, opoznienie_s)."""

    def __init__(self):
        self.queue = []
        self.calls = 0


@pytest.fixture
def server():
    script = Script()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            script.calls += 1
            status, body, delay = script.queue.pop(0) if script.queue else (200, '{"ok": true}', 0)
            if delay:
                time.sleep(delay)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{srv.server_port}/test"
    yield script, url
    srv.shutdown()


@pytest.fixture(autouse=True)
def fast_session(monkeypatch):
    """Sesja bez czekania miedzy ponowieniami (backoff 0) i z krotkim timeoutem."""
    monkeypatch.setattr(http, "_session", http.make_session(total=3, backoff=0))
    monkeypatch.setattr(http, "TIMEOUT", (1, 0.5))


def test_429_jest_ponawiane_az_do_sukcesu(server):
    script, url = server
    script.queue = [(429, "{}", 0), (429, "{}", 0), (200, '{"x": 1}', 0)]
    before = http.CountingRetry.count
    assert http.get_json(url, headers={}) == {"x": 1}
    assert script.calls == 3
    assert http.CountingRetry.count - before == 2


def test_429_po_wyczerpaniu_prob_daje_RateLimitError(server):
    script, url = server
    script.queue = [(429, "{}", 0)] * 10
    with pytest.raises(RateLimitError):
        http.get_json(url, headers={}, path="/order/checkout-forms")
    assert script.calls == 4  # 1 proba + 3 ponowienia


def test_500_po_ponowieniach_daje_ApiError(server):
    script, url = server
    script.queue = [(503, "{}", 0)] * 10
    with pytest.raises(ApiError) as e:
        http.get_json(url, headers={})
    assert e.value.status == 503


def test_401_nie_jest_ponawiane(server):
    script, url = server
    script.queue = [(401, "{}", 0)]
    with pytest.raises(AuthError):
        http.get_json(url, headers={})
    assert script.calls == 1


def test_zly_json_daje_BadResponseError(server):
    script, url = server
    script.queue = [(200, "<html>blad</html>", 0)]
    with pytest.raises(BadResponseError):
        http.get_json(url, headers={})


def test_timeout_daje_NetworkError(server):
    script, url = server
    script.queue = [(200, "{}", 1.5)] * 10
    with pytest.raises(NetworkError):
        http.get_json(url, headers={})


def test_komunikat_bledu_nie_zawiera_parametrow_ani_tokenu(server):
    script, url = server
    script.queue = [(404, "{}", 0)]
    with pytest.raises(ApiError) as e:
        http.get_json(
            url, headers={"Authorization": "Bearer SEKRET123"}, params={"refresh_token": "abc"}, path="/x"
        )
    assert "SEKRET123" not in str(e.value) and "abc" not in str(e.value)


def test_redact_maskuje_tokeny():
    s = redact("Authorization: Bearer eyJhbGciOi.abc-123 refresh_token=xyz&x=1")
    assert "eyJhbGciOi" not in s and "xyz" not in s
    assert "Bearer ***" in s


# ---------------------------------------------------------------- rejestr ETL (baza)


@pytest.fixture
def clean_runs(engine):
    """Usuwa po tescie wpisy etl_run i zamowienia testowe."""
    with engine.connect() as c:
        max_run = c.execute(text("SELECT coalesce(max(run_id), 0) FROM etl_run")).scalar()
    yield
    with engine.begin() as c:
        c.execute(
            text(
                "DELETE FROM order_item WHERE order_id IN (SELECT order_id FROM customer_order WHERE external_id LIKE 'TEST-%')"
            )
        )
        c.execute(text("DELETE FROM customer_order WHERE external_id LIKE 'TEST-%'"))
        c.execute(text("DELETE FROM etl_run WHERE run_id > :m"), {"m": max_run})


def test_drugi_rownolegly_przebieg_jest_blokowany(engine, clean_runs):
    from app.etl.runner import etl_run

    with etl_run(engine, 1, "test_lock"):
        with pytest.raises(EtlLockedError):
            with etl_run(engine, 1, "test_lock"):
                pass
    # po zakonczeniu pierwszego blokada jest zwolniona
    with etl_run(engine, 1, "test_lock"):
        pass


def test_blad_zapisuje_status_error_i_nie_przesuwa_punktu_startu(engine, clean_runs):
    from app.etl.runner import etl_run, last_ok_start

    with etl_run(engine, 1, "test_resume") as r:
        r.read, r.inserted = 5, 5
    with engine.connect() as c:
        ok_start = last_ok_start(c, 1, "test_resume")

    with pytest.raises(RuntimeError):
        with etl_run(engine, 1, "test_resume") as r:
            r.read = 3
            raise RuntimeError("awaria na drugiej stronie, token=ABCDEF")

    with engine.connect() as c:
        assert last_ok_start(c, 1, "test_resume") == ok_start
        row = c.execute(
            text("""SELECT status, error_code, error, rows_read FROM etl_run
                                WHERE entity='test_resume' ORDER BY run_id DESC LIMIT 1""")
        ).one()
    assert row.status == "error" and row.error_code == "RuntimeError" and row.rows_read == 3
    assert "ABCDEF" not in row.error


def _form(i, amount="123.00"):
    return {
        "id": f"TEST-{i}",
        "status": "READY_FOR_PROCESSING",
        "updatedAt": "2026-06-01T10:00:00.000Z",
        "summary": {"totalToPay": {"amount": amount, "currency": "PLN"}},
        "delivery": {"cost": {"amount": "0.00"}, "address": {"street": "Tajna 1"}},
        "buyer": {"email": "jan@example.com"},
        "lineItems": [
            {
                "boughtAt": "2026-06-01T10:00:00.000Z",
                "quantity": 1,
                "price": {"amount": amount},
                "offer": {"id": "1", "name": "Produkt testowy"},
            }
        ],
    }


def test_wznowienie_po_awarii_bez_luk_i_duplikatow(engine, clean_runs, monkeypatch):
    """Awaria na 2. stronie -> nic nie zapisane (jedna transakcja), status error.
    Ponowny przebieg -> wszystkie zamowienia raz, bez danych osobowych."""
    from app.etl import orders

    monkeypatch.setattr(orders, "get_access_token", lambda ch: "token")
    monkeypatch.setattr(orders, "get_engine", lambda: engine)

    def broken(*a, **k):
        yield from (_form(i) for i in range(3))  # strona 1
        raise ApiError(503, "/order/checkout-forms")  # strona 2

    monkeypatch.setattr(orders, "fetch_forms", broken)
    with pytest.raises(ApiError):
        orders.run(1, od="2001-01-01")
    with engine.connect() as c:
        n = c.execute(text("SELECT count(*) FROM customer_order WHERE external_id LIKE 'TEST-%'")).scalar()
    assert n == 0

    monkeypatch.setattr(orders, "fetch_forms", lambda *a, **k: (_form(i) for i in range(5)))
    r = orders.run(1, od="2001-01-01")
    assert (r.read, r.inserted, r.updated) == (5, 5, 0)
    r = orders.run(1, od="2001-01-01")  # powtorzenie: same aktualizacje
    assert (r.read, r.inserted, r.updated) == (5, 0, 5)

    with engine.connect() as c:
        n, raw = c.execute(
            text("""SELECT count(*), string_agg(raw_payload::text, '')
                                   FROM customer_order WHERE external_id LIKE 'TEST-%'""")
        ).one()
        statuses = [
            s
            for (s,) in c.execute(
                text("SELECT status FROM etl_run WHERE entity='orders_backfill' ORDER BY run_id DESC LIMIT 3")
            )
        ]
    assert n == 5
    assert "jan@example.com" not in raw and "Tajna" not in raw
    assert statuses == ["ok", "ok", "error"]
