"""Wlasne wyjatki systemu.

Dzieki nim CLI i rejestr etl_run dostaja krotki, bezpieczny kod bledu
(bez tokenow, kluczy API i pelnych adresow URL z parametrami).
"""


class ThesisError(Exception):
    """Baza dla wszystkich bledow systemu."""

    code = "error"


class ConfigError(ThesisError):
    """Brakuje zmiennej w .env albo ma zla wartosc."""

    code = "config"


class ApiError(ThesisError):
    """API platformy zwrocilo blad HTTP (po wyczerpaniu ponowien)."""

    code = "api"

    def __init__(self, status: int, path: str, message: str = ""):
        self.status = status
        self.path = path
        super().__init__(f"HTTP {status} dla {path}" + (f": {message}" if message else ""))


class AuthError(ApiError):
    """401/403 - brak lub wygasniecie uprawnien."""

    code = "auth"


class RateLimitError(ApiError):
    """429 - przekroczony limit zapytan, mimo ponowien."""

    code = "rate_limit"


class BadResponseError(ThesisError):
    """Odpowiedz nie jest poprawnym JSON-em albo ma nieoczekiwany ksztalt."""

    code = "bad_response"


class NetworkError(ThesisError):
    """Timeout albo zerwane polaczenie (po wyczerpaniu ponowien)."""

    code = "network"


class EtlLockedError(ThesisError):
    """Ten sam przebieg ETL juz trwa w innym procesie."""

    code = "locked"
