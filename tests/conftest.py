"""Wspolne elementy testow.

Testy jednostkowe (test_unit.py) nie potrzebuja bazy ani internetu.
Testy na bazie (test_baza.py) wymagaja dzialajacego kontenera thesis_db;
gdy baza jest niedostepna, sa pomijane (SKIPPED), a nie oznaczane jako bledne.
"""

import pytest
from sqlalchemy import text

from app.db import get_engine


@pytest.fixture(scope="session")
def engine():
    eng = get_engine()
    try:
        with eng.connect() as c:
            c.execute(text("SELECT 1"))
    except Exception as e:  # brak Dockera / kontenera
        pytest.skip(f"Baza niedostepna: {e.__class__.__name__}")
    return eng


@pytest.fixture
def tx(engine):
    """Polaczenie w transakcji wycofywanej po tescie (baza zostaje bez zmian)."""
    conn = engine.connect()
    trans = conn.begin()
    try:
        yield conn
    finally:
        trans.rollback()
        conn.close()
