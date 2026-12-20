"""Automatyczna ocena tytulow ofert Allegro (bez modelu AI, bez bazy).

Ocena porownuje propozycje z oryginalnym tytulem sprzedawcy:
  - pokrycie slow kluczowych: jaka czesc slow z oryginalu zostala w propozycji
    (oryginalne tytuly sa juz zoptymalizowane pod wyszukiwarke Allegro, wiec
    zgubienie frazy = gorsza widocznosc oferty),
  - wykorzystanie limitu 75 znakow,
  - czytelnosc: brak slow pisanych w calosci wielkimi literami (poza kodami
    modeli) i brak powtorzen,
  - nowe frazy ze specyfikacji produktu, ktorych nie bylo w oryginale
    (np. "filtr HEPA", "bezprzewodowy") - to jest wartosc dodana AI.
Warunki twarde (tytul odrzucony): pusty, dluzszy niz 75 znakow albo zawiera
oznaczenie z cyframi, ktorego nie ma w zrodle (oryginal + specyfikacja).

Te same funkcje oceniaja oryginal, dzieki czemu wiadomo, czy propozycja AI
jest lepsza od tytulu, ktory juz jest na Allegro.
"""

import re
from dataclasses import dataclass, field

MAX_LEN = 75

# slowa bez znaczenia dla wyszukiwarki (nie licza sie do pokrycia)
STOPWORDS = {
    "i",
    "a",
    "w",
    "z",
    "ze",
    "na",
    "do",
    "dla",
    "od",
    "po",
    "o",
    "oraz",
    "lub",
    "the",
    "and",
    "with",
    "for",
    "+",
    "-",
    "x",
    "&",
}

WEIGHTS = {"coverage": 0.50, "fill": 0.20, "caps": 0.10, "dupes": 0.10, "extra": 0.10}
EXTRA_TARGET = 2  # tyle nowych fraz ze specyfikacji daje pelna premie

_TOKEN = re.compile(r"[0-9a-ząćęłńóśźż][0-9a-ząćęłńóśźż.,/]*", re.IGNORECASE)


def tokens(text):
    """Slowa i oznaczenia z tekstu, male litery, bez interpunkcji na brzegach."""
    out = []
    for t in _TOKEN.findall(text or ""):
        t = t.lower().strip(".,/")
        if t:
            out.append(t)
    return out


def keywords(text):
    """Slowa kluczowe: tokeny bez slow funkcyjnych, bez powtorzen, w kolejnosci."""
    seen, out = set(), []
    for t in tokens(text):
        if t in STOPWORDS or len(t) < 2 or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out


def _has_digit(t):
    return any(c.isdigit() for c in t)


def _squash(text):
    """Tekst bez spacji i znakow '/,.-' - '12V 2000A' i '12V2000A' daja to samo."""
    return re.sub(r"[\s/,.\-]+", "", (text or "").lower())


def _stem(word):
    """Bardzo prosty rdzen dla odmiany polskich wyrazow
    (oryginalny/oryginalna, odkurzacza/odkurzacz)."""
    return word[:5] if len(word) >= 6 else word


def contains_keyword(candidate, kw):
    """Czy propozycja zawiera slowo kluczowe (oznaczenia z cyframi dokladnie,
    slowa z tolerancja odmiany)."""
    if _has_digit(kw):
        return _squash(kw) in _squash(candidate)
    cand_stems = {_stem(t) for t in tokens(candidate)}
    return _stem(kw) in cand_stems


def missing_keywords(original, candidate):
    return [k for k in keywords(original) if not contains_keyword(candidate, k)]


def invented_tokens(source, generated):
    """Oznaczenia z cyframi (kody modeli, parametry) z propozycji, ktorych nie
    ma w zrodle. Zrodlo = oryginalny tytul + specyfikacja produktu."""
    norm = _squash(source)
    bad = []
    for tok in tokens(generated):
        if len(tok) >= 2 and _has_digit(tok) and _squash(tok) not in norm:
            bad.append(tok)
    return bad


def caps_words(text):
    """Slowa (>=4 litery) w calosci wielkimi literami, bez cyfr - Allegro
    zaleca ich unikanie. Kody modeli (V11, QP1924/22) nie sa liczone.
    W ocenie kara jest dopiero za 2 takie slowa (1 to zwykle marka, np. PARKSIDE)."""
    return [w for w in re.findall(r"\b[^\W\d_]{4,}\b", text or "") if w.isupper()]


def duplicate_words(text):
    seen, dup = set(), []
    for t in tokens(text):
        if t in STOPWORDS or len(t) < 3:
            continue
        s = _stem(t)
        if s in seen:
            dup.append(t)
        seen.add(s)
    return dup


def extra_keywords(original, spec_text, candidate):
    """Slowa kluczowe ze specyfikacji, ktorych nie ma w oryginale, a sa w propozycji."""
    out = []
    for k in keywords(spec_text):
        if len(k) < 3 or contains_keyword(original, k):
            continue
        if contains_keyword(candidate, k):
            out.append(k)
    return out


@dataclass
class TitleScore:
    title: str
    length: int
    coverage: float
    missing: list = field(default_factory=list)
    invented: list = field(default_factory=list)
    caps: list = field(default_factory=list)
    dupes: list = field(default_factory=list)
    extra: list = field(default_factory=list)
    score: float = 0.0
    valid: bool = True
    problems: list = field(default_factory=list)


def score_title(title, original, spec_text=""):
    """Ocena 0-1 (wyzej = lepiej). valid=False, gdy narusza warunek twardy."""
    title = (title or "").strip()
    kws = keywords(original)
    missing = missing_keywords(original, title)
    coverage = 1.0 if not kws else 1 - len(missing) / len(kws)
    invented = invented_tokens(f"{original} {spec_text}", title)
    caps = caps_words(title)
    dupes = duplicate_words(title)
    fill = min(len(title) / MAX_LEN, 1.0)
    extra = extra_keywords(original, spec_text, title)

    problems = []
    if not title:
        problems.append("pusty tytul")
    if len(title) > MAX_LEN:
        problems.append(f"ma {len(title)} znakow, limit Allegro to {MAX_LEN}")
    if invented:
        problems.append("oznaczenia spoza oryginalu i specyfikacji: " + ", ".join(invented))
    valid = not problems

    score = (
        WEIGHTS["coverage"] * coverage
        + WEIGHTS["fill"] * fill
        + WEIGHTS["caps"] * (0.0 if len(caps) >= 2 else 1.0)
        + WEIGHTS["dupes"] * (0.0 if dupes else 1.0)
        + WEIGHTS["extra"] * min(len(extra) / EXTRA_TARGET, 1.0)
    )
    return TitleScore(
        title=title,
        length=len(title),
        coverage=round(coverage, 3),
        missing=missing,
        invented=invented,
        caps=caps,
        dupes=dupes,
        extra=extra,
        score=round(score if valid else 0.0, 3),
        valid=valid,
        problems=problems,
    )


def best_of(candidates, original, spec_text=""):
    """Najlepsza poprawna propozycja (TitleScore) albo None, gdy zadna nie
    spelnia warunkow twardych. Zwraca tez oceny wszystkich propozycji."""
    scored = [score_title(c, original, spec_text) for c in candidates if c]
    valid = [s for s in scored if s.valid]
    best = max(valid, key=lambda s: (s.score, s.length)) if valid else None
    return best, scored
