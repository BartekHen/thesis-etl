"""Sprawdzenie konfiguracji (.env) przed uruchomieniem.

Kazda grupa polecen potrzebuje innych zmiennych. Zamiast KeyError w polowie
pobierania, system od razu podaje liste brakujacych pozycji.
"""

import os

from dotenv import load_dotenv

from app.exceptions import ConfigError

load_dotenv()

REQUIRED = {
    "db": ["DB_USER", "DB_PASSWORD", "DB_NAME"],
    "allegro": ["ALLEGRO_CLIENT_ID", "ALLEGRO_CLIENT_SECRET", "ALLEGRO_USER_AGENT"],
    "empik": ["EMPIK_API_KEY"],
    "ai": ["GEMINI_API_KEY"],
}


def missing(group: str) -> list[str]:
    return [name for name in REQUIRED[group] if not os.getenv(name)]


def require(*groups: str) -> None:
    """Rzuca ConfigError z lista brakow, np. require('db', 'allegro')."""
    lacking = [name for g in groups for name in missing(g)]
    if lacking:
        raise ConfigError("Brak w .env: " + ", ".join(lacking) + " (wzor: .env.example)")


def report() -> dict[str, list[str]]:
    """Stan wszystkich grup - dla polecenia `python -m app.cli validate`."""
    return {g: missing(g) for g in REQUIRED}
