"""Konfiguracja logow: jeden format dla calego systemu.

Poziom ustawia zmienna LOG_LEVEL (domyslnie INFO). Opcjonalnie LOG_FILE
zapisuje logi rowniez do pliku. Filtr maskuje tokeny i klucze API,
zeby nie trafily do konsoli ani do pliku.
"""

import logging
import os
import re

_SECRET_PATTERNS = [
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"((?:access_token|refresh_token|api_key|key|token)=)[^&\s]+", re.IGNORECASE),
    re.compile(r"(\"(?:access_token|refresh_token)\"\s*:\s*\")[^\"]+"),
]


def redact(text: str) -> str:
    """Zamienia tokeny i klucze na '***'."""
    for p in _SECRET_PATTERNS:
        text = p.sub(r"\1***", text)
    for name in ("EMPIK_API_KEY", "GEMINI_API_KEY", "ALLEGRO_CLIENT_SECRET", "DB_PASSWORD"):
        val = os.getenv(name)
        if val and len(val) >= 6:
            text = text.replace(val, "***")
    return text


class RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        record.msg = redact(msg)
        record.args = ()
        return True


_configured = False


def setup_logging(level: str | None = None) -> None:
    """Wywolywane raz na starcie (CLI albo python -m app.etl...)."""
    global _configured
    if _configured:
        return
    level = (level or os.getenv("LOG_LEVEL", "INFO")).upper()
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    log_file = os.getenv("LOG_FILE")
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(level)
    for h in handlers:
        h.setFormatter(fmt)
        h.addFilter(RedactFilter())
        root.addHandler(h)
    # ponowienia urllib3 widoczne jako WARNING, reszta bibliotek ciszej
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    _configured = True
