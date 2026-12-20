"""Specyfikacje produktow (app/ai/product_specs.csv) - fakty, z ktorych AI
moze korzystac przy tytulach i opisach. Grupa produktu = ta sama co w kosztach
(app/costs/rules.py), wiec specyfikacja jest wybierana automatycznie."""

import csv
from functools import cache
from pathlib import Path

SPECS_FILE = Path(__file__).with_name("product_specs.csv")


@cache
def load_specs(path=SPECS_FILE):
    with open(path, encoding="utf-8") as f:
        return {r["grupa"]: r for r in csv.DictReader(f, delimiter=";")}


def spec_text(spec):
    """Specyfikacja jako tekst dla modelu (pomija puste pola)."""
    if not spec:
        return ""
    parts = [
        f"Produkt: {spec['produkt']}",
        f"Marka: {spec['marka']}" if spec.get("marka") else "",
        f"Model: {spec['model']}" if spec.get("model") else "",
        f"Cechy: {spec['cechy']}" if spec.get("cechy") else "",
        f"W zestawie: {spec['zestaw']}" if spec.get("zestaw") else "",
    ]
    return "\n".join(p for p in parts if p)
