"""Testy automatycznej oceny tytulow i wyboru propozycji v4 (bez sieci i bazy).

Uruchomienie: python -m pytest tests/test_title_quality.py -v
"""

from types import SimpleNamespace

from app.ai import title_quality as tq
from app.ai import titles

ORIG = "5w1 POWERBANK BOOSTER STARTER 12V2000A URZĄDZENIE ROZRUCHOWE AWARYJNE KABLE"
SPEC = (
    "Produkt: Urządzenie rozruchowe (booster, jump starter)\n"
    "Cechy: 12V, 2000A, 5w1, funkcja powerbanku\n"
    "W zestawie: kable rozruchowe, ładowarka, instrukcja PL"
)


def test_pokrycie_toleruje_odmiane_i_rozdzielone_parametry():
    cand = "Booster starter 12V 2000A 5w1 powerbank urządzenie rozruchowe awaryjne kable"
    assert tq.missing_keywords(ORIG, cand) == []


def test_pokrycie_wykrywa_zgubione_slowa():
    cand = "Powerbank booster starter 12V 2000A kable"
    missing = tq.missing_keywords(ORIG, cand)
    assert "awaryjne" in missing and "5w1" in missing


def test_tytul_za_dlugi_jest_odrzucony():
    s = tq.score_title("x" * 76, ORIG)
    assert not s.valid and s.score == 0


def test_wymyslony_parametr_jest_odrzucony():
    s = tq.score_title("Booster 12V 3000A kable rozruchowe", ORIG, SPEC)
    assert not s.valid and "3000a" in s.invented


def test_parametr_ze_specyfikacji_nie_jest_wymyslony():
    o = "Odkurzacz pionowy Laresar X11"
    s = tq.score_title("Odkurzacz pionowy Laresar X11 550W", o, "Cechy: 550W")
    assert s.valid and s.invented == []


def test_wielkie_litery_obnizaja_ocene():
    lower = "Powerbank booster starter 12V2000A urządzenie rozruchowe awaryjne kable 5w1"
    assert tq.score_title(lower, ORIG).score > tq.score_title(ORIG, ORIG).score


def test_nowe_frazy_ze_specyfikacji_daja_premie():
    base = "Booster starter 12V2000A 5w1 powerbank urządzenie rozruchowe awaryjne kable"
    more = "Booster jump starter 12V2000A 5w1 powerbank rozruchowe awaryjne kable"
    assert tq.score_title(more, ORIG, SPEC).extra == ["jump"]
    assert tq.score_title(base, ORIG, SPEC).extra == []


def test_best_of_wybiera_najlepsza_poprawna():
    cands = [
        "x" * 80,  # za dlugi
        "Powerbank booster 12V 2000A kable",  # gubi slowa
        "Booster starter 12V2000A 5w1 powerbank urządzenie rozruchowe awaryjne kable",
    ]
    best, scored = tq.best_of(cands, ORIG, SPEC)
    assert best.title == cands[2]
    assert len(scored) == 3 and not scored[0].valid


class FakeModels:
    """Udaje klienta Gemini: zwraca kolejne odpowiedzi JSON."""

    def __init__(self, answers):
        self.answers, self.prompts = list(answers), []

    def generate_content(self, model, contents, config):
        self.prompts.append(contents)
        return SimpleNamespace(
            text=self.answers.pop(0),
            usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=20),
        )


def test_v4_ponawia_z_informacja_o_bledach(monkeypatch):
    monkeypatch.setattr(titles, "PAUSE", 0)
    good = "Booster starter 12V2000A 5w1 powerbank urządzenie rozruchowe awaryjne kable"
    fake = FakeModels(['{"titles": ["Booster 12V 2000A"]}', f'{{"titles": ["{good}"]}}'])
    client = SimpleNamespace(models=fake)
    r = titles.generate_title_v4(client, ORIG, SPEC, model="test")
    assert r["best"].title == good and r["attempts"] == 2
    assert "pominięte słowa kluczowe" in fake.prompts[1]
    assert r["tokens_in"] == 200
    assert titles.status_v4(r) == "ok"


def test_v4_oryginal_lepszy_gdy_propozycja_krotsza(monkeypatch):
    monkeypatch.setattr(titles, "PAUSE", 0)
    o = "Laresar V7 odkurzacz pionowy bezprzewodowy 500W 50000Pa 60min HEPA filtr"
    weak = '{"titles": ["Laresar V7 odkurzacz pionowy 500W 50000Pa 60min HEPA filtr bezprzewodowy"]}'
    client = SimpleNamespace(models=FakeModels([weak] * 3))
    r = titles.generate_title_v4(client, o, "", model="test")
    assert r["best"].missing == []
    assert titles.status_v4(r) in ("ok", "original_better")


def test_v4_status_gubi_slowa_nawet_przy_wyzszej_ocenie(monkeypatch):
    monkeypatch.setattr(titles, "PAUSE", 0)
    lost = '{"titles": ["Powerbank booster starter 12V2000A urządzenie rozruchowe awaryjne 5w1"]}'
    client = SimpleNamespace(models=FakeModels([lost] * 3))
    r = titles.generate_title_v4(client, ORIG, SPEC, model="test")
    assert r["best"].missing == ["kable"]
    assert titles.status_v4(r) == "keywords_lost"
