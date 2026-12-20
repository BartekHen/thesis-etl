"""Porownanie wersji promptu tytulow wg tej samej automatycznej oceny
(app/ai/title_quality.py) - takze dla wersji wygenerowanych przed jej powstaniem.

Wynik: tabela per wersja (srednia ocena, pokrycie slow kluczowych, dlugosc,
odsetek propozycji lepszych od oryginalu) i opcjonalnie CSV ze szczegolami.

Uzycie:
  python -m app.ai.evaluate --channel 1
  python -m app.ai.evaluate --channel 1 --csv data/ocena_tytulow.csv
"""

import argparse

import pandas as pd
from sqlalchemy import text

from app.ai import title_quality as tq
from app.ai.specs import load_specs, spec_text
from app.db import get_engine


def _spec_for(name, specs):
    try:
        from app.costs.rules import classify

        group = classify(name.lower().strip())
    except FileNotFoundError:
        group = None
    return spec_text(specs.get(group)) if group else ""


def evaluate(conn, channel_id):
    rows = conn.execute(
        text("""
        SELECT prompt_version, model, original_text, generated_text
        FROM ai_content
        WHERE channel_id = :ch AND content_type = 'title'
    """),
        {"ch": channel_id},
    ).all()
    specs = load_specs()
    out = []
    for pv, model, orig, gen in rows:
        spec = _spec_for(orig or "", specs)
        s = tq.score_title(gen, orig, spec)
        o = tq.score_title(orig, orig, spec)
        out.append(
            {
                "wersja": pv,
                "model": model,
                "oryginal": orig,
                "propozycja": gen,
                "dlugosc": s.length,
                "ocena": s.score,
                "ocena_oryginalu": o.score,
                "pokrycie": s.coverage,
                "poprawny": s.valid,
                "lepszy_od_oryginalu": s.valid and s.score >= o.score,
                "pominiete": ", ".join(s.missing),
                "nowe_frazy": ", ".join(s.extra),
                "problemy": "; ".join(s.problems),
            }
        )
    return pd.DataFrame(out)


def summary(df):
    return (
        df.groupby(["wersja", "model"])
        .agg(
            n=("ocena", "size"),
            sr_ocena=("ocena", "mean"),
            sr_ocena_oryginalu=("ocena_oryginalu", "mean"),
            sr_pokrycie=("pokrycie", "mean"),
            sr_dlugosc=("dlugosc", "mean"),
            proc_poprawnych=("poprawny", "mean"),
            proc_lepszych=("lepszy_od_oryginalu", "mean"),
        )
        .round(3)
        .reset_index()
    )


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", type=int, default=1)
    ap.add_argument("--csv", help="zapisz szczegoly do pliku CSV")
    args = ap.parse_args(argv)
    with get_engine().connect() as conn:
        df = evaluate(conn, args.channel)
    if df.empty:
        print("Brak tytulow w ai_content dla tego kanalu.")
        return
    pd.set_option("display.width", 200)
    print(summary(df).to_string(index=False))
    if args.csv:
        df.to_csv(args.csv, index=False, sep=";", encoding="utf-8-sig")
        print(f"Szczegoly: {args.csv}")


if __name__ == "__main__":
    main()
