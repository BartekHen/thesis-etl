"""Testy jednostkowe - bez bazy danych i bez internetu.

Uruchomienie: python -m pytest tests/test_unit.py -v
"""

import re
import subprocess
from pathlib import Path

import pytest

from app.costs import rules
from app.etl.empik_orders import sanitize as sanitize_empik
from app.etl.orders import sanitize as sanitize_allegro

ROOT = Path(__file__).resolve().parent.parent
EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.IGNORECASE)


# ---------- WN-3: usuwanie danych osobowych przed zapisem ----------


def allegro_form():
    return {
        "id": "abc",
        "buyer": {
            "login": "jan_k",
            "email": "jan@example.com",
            "firstName": "Jan",
            "lastName": "Kowalski",
            "phoneNumber": "600100200",
        },
        "invoice": {"address": {"street": "Prosta 1"}, "required": True},
        "messageToSeller": "prosze o kontakt jan@example.com",
        "note": {"text": "kupujacy: jan@example.com"},
        "delivery": {
            "address": {"street": "Prosta 1", "city": "Wroclaw"},
            "pickupPoint": {"id": "WRO01"},
            "cost": {"amount": "9.99", "currency": "PLN"},
        },
        "summary": {"totalToPay": {"amount": "109.99", "currency": "PLN"}},
        "lineItems": [{"quantity": 1, "price": {"amount": "100.00"}}],
    }


def test_wn3_allegro_sanitize_usuwa_dane_osobowe():
    out = sanitize_allegro(allegro_form())
    assert "buyer" not in out and "invoice" not in out
    assert "messageToSeller" not in out and "note" not in out
    assert "address" not in out["delivery"]
    assert "pickupPoint" not in out["delivery"]
    assert not EMAIL.search(str(out))


def test_wn3_allegro_sanitize_zostawia_dane_do_analizy():
    out = sanitize_allegro(allegro_form())
    assert out["delivery"]["cost"]["amount"] == "9.99"
    assert out["summary"]["totalToPay"]["amount"] == "109.99"
    assert out["lineItems"]


def test_wn3_allegro_sanitize_nie_zmienia_oryginalu():
    form = allegro_form()
    sanitize_allegro(form)
    assert "buyer" in form and "address" in form["delivery"]


def test_wn3_empik_sanitize_usuwa_dane_osobowe():
    order = {
        "order_id": "E-1",
        "customer": {"firstname": "Jan", "lastname": "Kowalski"},
        "customer_notification_email": "jan@example.com",
        "billing_address": {"street_1": "Prosta 1"},
        "shipping_address": {"street_1": "Prosta 1"},
        "order_additional_fields": [{"code": "x", "value": "jan@example.com"}],
        "total_price": 100.0,
        "total_commission": 10.0,
    }
    out = sanitize_empik(order)
    for k in (
        "customer",
        "customer_notification_email",
        "billing_address",
        "shipping_address",
        "order_additional_fields",
    ):
        assert k not in out
    assert out["total_commission"] == 10.0
    assert not EMAIL.search(str(out))


# ---------- WF-6 / WN-7: reguly produktow i koszty z pliku CSV ----------

CSV_HEADER = "grupa;wzorzec;wyklucz;priorytet;zrodlo_kosztu;koszt_netto\n"


@pytest.fixture
def csv_rules(tmp_path, monkeypatch):
    """Podmienia plik regul na tymczasowy CSV o podanej tresci."""

    def make(body):
        p = tmp_path / "produkty.csv"
        p.write_text(CSV_HEADER + body, encoding="utf-8")
        monkeypatch.setattr(rules, "PRODUCTS_FILE", p)
        rules._load.cache_clear()
        return p

    yield make
    rules._load.cache_clear()


def test_wf6_regula_and_or(csv_rules):
    csv_rules(
        "papier_af;papier & fryer|frytkownic;;10;break_even;\n"
        "frytkownica;frytkownica|airfryer;;20;faktury_pl;500\n"
    )
    assert rules.classify("papier do frytkownicy 50 szt") == "papier_af"
    assert rules.classify("frytkownica beztluszczowa 5l") == "frytkownica"
    assert rules.classify("papier do drukarki") is None


def test_wf6_priorytet_wygrywa_najmniejszy(csv_rules):
    csv_rules(
        "v11;\\bv11\\b;;360;faktury_aliexpress;351\nbat_v11;^bateria & \\bv11\\b;;70;faktury_aliexpress;125\n"
    )
    assert rules.classify("bateria do odkurzacza v11") == "bat_v11"
    assert rules.classify("odkurzacz v11 pionowy") == "v11"


def test_wf6_wyklucz_i_grupa_bez_kosztu(csv_rules):
    csv_rules("projektor;projektor;uchwyt;10;faktury_aliexpress;217\n-;^bateria;;20;;\n")
    assert rules.classify("projektor hy300 4k") == "projektor"
    assert rules.classify("uchwyt na projektor") is None
    assert rules.classify("bateria zamiennik") is None


def test_wf6_koszt_i_zrodlo_z_csv(csv_rules):
    csv_rules("m3;\\bm3\\b;;10;faktury_aliexpress;444\nkabel;kabel;;20;break_even;\n")
    assert rules.unit_cost("m3") == 444
    assert rules.cost_source("m3") == "faktury_aliexpress"
    assert rules.is_break_even("kabel")


def test_wn7_zmiana_kosztu_bez_zmiany_kodu(csv_rules):
    csv_rules("m3;\\bm3\\b;;10;faktury_aliexpress;444\n")
    assert rules.unit_cost("m3") == 444
    csv_rules("m3;\\bm3\\b;;10;faktury_aliexpress;450\n")
    assert rules.unit_cost("m3") == 450


@pytest.mark.parametrize(
    "body, komunikat",
    [
        ("x;(;;10;deklaracja;1\n", "bledny wzorzec"),
        ("x;abc;;10;nieznane;1\n", "nieznane zrodlo"),
        ("x;abc;;dziesiec;deklaracja;1\n", "nie jest liczba"),
        ("x;a;;10;deklaracja;1\nx;b;;20;deklaracja;2\n", "rozne koszty"),
    ],
)
def test_wf6_bledny_plik_daje_czytelny_blad(csv_rules, body, komunikat):
    csv_rules(body)
    with pytest.raises(ValueError, match=komunikat):
        rules.classify("abc")


def test_wf6_prawdziwy_plik_kazda_grupa_ma_koszt():
    """Kazda grupa w data/produkty.csv ma koszt albo zrodlo break_even."""
    path = ROOT / "data" / "produkty.csv"
    if not path.exists():
        pytest.skip("brak data/produkty.csv (plik poza repozytorium)")
    rules._load.cache_clear()
    rule_list, costs, sources = rules._load(path)
    groups = {r.group for r in rule_list if r.group != rules.NO_GROUP}
    bez_kosztu = [g for g in groups if g not in costs and sources.get(g) != "break_even"]
    assert not bez_kosztu, f"grupy bez kosztu: {bez_kosztu}"


# ---------- WF-10: wykrywanie wymyslonych oznaczen w tytulach AI ----------


def test_wf10_wykrywa_wymyslony_model():
    from app.ai.titles import invented_tokens

    assert invented_tokens("Odkurzacz V11 2500mAh", "Odkurzacz V12 2500mAh") == ["v12"]


def test_wf10_akceptuje_tytul_bez_zmian_parametrow():
    from app.ai.titles import invented_tokens

    assert invented_tokens("Odkurzacz pionowy V11 2500mAh HEPA", "Odkurzacz V11 pionowy HEPA 2500mAh") == []


# ---------- WN-1: tylko odczyt z API platform ----------


def test_wn1_brak_zapytan_zapisu_do_api():
    """W kodzie nie ma PUT/PATCH/DELETE, a POST jest tylko w autoryzacji."""
    problemy = []
    for f in (ROOT / "app").rglob("*.py"):
        src = f.read_text(encoding="utf-8")
        rel = f.relative_to(ROOT).as_posix()
        for m in ("put", "patch", "delete"):
            if re.search(rf"requests\.{m}\(", src):
                problemy.append(f"{rel}: requests.{m}")
        if "requests.post(" in src and rel != "app/auth.py":
            problemy.append(f"{rel}: requests.post")
    assert not problemy, problemy


def test_wn1_tylko_zakresy_odczytu():
    from app.auth import SCOPES

    scopes = SCOPES.split()
    assert scopes and all(s.endswith(":read") for s in scopes), scopes


# ---------- WN-2: sekrety poza repozytorium ----------


def _git(*args):
    try:
        return subprocess.run(
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git niedostepny albo to nie jest repozytorium")


def test_wn2_gitignore_chroni_sekrety_i_dane():
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    for wpis in (".env", "data/", "*.dump", "faktury/"):
        assert wpis in ignored, f"brak {wpis} w .gitignore"
    tracked = _git("ls-files").split()
    zakazane = [
        f for f in tracked if f == ".env" or f.startswith(("data/", "faktury/")) or f.endswith(".dump")
    ]
    assert not zakazane, zakazane


def test_wn2_brak_kluczy_w_repozytorium_i_historii():
    """Wartosci kluczy z .env nie wystepuja w zadnej wersji plikow w historii Git."""
    env = ROOT / ".env"
    if not env.exists():
        pytest.skip("brak .env")
    sekrety = {}
    for line in env.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            v = v.strip().strip('"').strip("'")
            if len(v) >= 12 and any(s in k for s in ("SECRET", "KEY", "PASSWORD", "TOKEN")):
                sekrety[k.strip()] = v
    historia = _git("log", "--all", "-p", "--no-color")
    znalezione = [k for k, v in sekrety.items() if v in historia]
    # w komunikacie tylko nazwy zmiennych, nigdy wartosci
    assert not znalezione, f"klucze w historii Git: {znalezione}"
