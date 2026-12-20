"""Wspolny klient HTTP dla API platform (tylko zapytania GET).

- timeout: 5 s na polaczenie, 30 s na odpowiedz,
- ponowienia: 429 i 5xx oraz zerwane polaczenia, z rosnaca przerwa
  (1, 2, 4, 8 s) i z uwzglednieniem naglowka Retry-After,
- bledy zamieniane na wyjatki z app.exceptions - bez tokenow i bez
  parametrow zapytania w komunikacie.
"""

import logging
import os

import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from app.exceptions import ApiError, AuthError, BadResponseError, NetworkError, RateLimitError

load_dotenv()
log = logging.getLogger(__name__)

API = "https://api.allegro.pl"
USER_AGENT = os.getenv("ALLEGRO_USER_AGENT", "")
TIMEOUT = (5, 30)
RETRY_STATUSES = (429, 500, 502, 503, 504)


class CountingRetry(Retry):
    """Retry, ktory liczy ponowienia (do kolumny etl_run.retries)."""

    count = 0

    def increment(self, *args, **kwargs):
        CountingRetry.count += 1
        log.warning("Ponowienie zapytania nr %s", CountingRetry.count)
        return super().increment(*args, **kwargs)


def make_session(total: int = 4, backoff: float = 1.0) -> requests.Session:
    retry = CountingRetry(
        total=total,
        connect=3,
        read=3,
        status=total,
        backoff_factor=backoff,
        status_forcelist=RETRY_STATUSES,
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
        raise_on_status=False,  # po ostatniej probie zwroc odpowiedz, ocenimy ja nizej
    )
    s = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


_session: requests.Session | None = None


def session() -> requests.Session:
    global _session
    if _session is None:
        _session = make_session()
    return _session


def get_json(url: str, headers: dict, params: dict | None = None, path: str | None = None):
    """GET + kontrola statusu + parsowanie JSON. `path` trafia do komunikatu bledu."""
    path = path or url
    try:
        r = session().get(url, headers=headers, params=params, timeout=TIMEOUT)
    except (requests.Timeout, requests.ConnectionError) as e:
        raise NetworkError(f"{e.__class__.__name__} dla {path}") from None
    if r.status_code in (401, 403):
        raise AuthError(r.status_code, path)
    if r.status_code == 429:
        raise RateLimitError(429, path)
    if r.status_code >= 400:
        raise ApiError(r.status_code, path)
    try:
        return r.json()
    except ValueError:
        raise BadResponseError(f"Odpowiedz z {path} nie jest JSON-em") from None


def allegro_get(path: str, token: str, params: dict | None = None):
    return get_json(
        f"{API}{path}",
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.allegro.public.v1+json",
            "Accept-Language": "pl-PL",
            "Authorization": f"Bearer {token}",
        },
        params=params,
        path=path,
    )
