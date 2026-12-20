"""Generowanie propozycji tytulow ofert Allegro modelem Google Gemini.

Wersje promptu:
  title_v1-v3  model dostaje tylko oryginalny tytul (historia eksperymentu;
               wynik: tytuly krotsze, gubia 15-20% slow kluczowych),
  title_v4     (domyslna) model dostaje tytul + specyfikacje produktu i liste
               slow kluczowych, zwraca kilka propozycji w JSON; system ocenia je
               automatycznie (app/ai/title_quality.py), wybiera najlepsza
               i porownuje z oryginalem.

Propozycje trafiaja tylko do tabeli ai_content - nic nie jest publikowane na
Allegro (system ma wylacznie uprawnienia odczytu).

Uzycie:
  python -m app.ai.titles --channel 1 --limit 5
  python -m app.ai.titles --channel 1 --limit 5 --model gemini-3.8-flash
"""

import argparse
import json
import os
import time

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from sqlalchemy import text

from app.ai import title_quality as tq
from app.ai.specs import load_specs, spec_text
from app.db import get_engine

load_dotenv()

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
MAX_LEN = tq.MAX_LEN
MAX_ATTEMPTS = 3
N_CANDIDATES = 3
PAUSE = float(os.getenv("AI_PAUSE", "7"))  # sekundy miedzy zapytaniami (limit darmowej warstwy)

PROMPTS = {
    "title_v1": (
        "Jesteś copywriterem ofert na Allegro. Skracasz i poprawiasz tytuły "
        "ofert po polsku. Tytuł ma mieć NAJWYŻEJ 75 znaków, zawierać markę, "
        "model i najważniejsze cechy produktu. Nie wymyślaj parametrów, "
        "których nie ma w oryginale. Nie używaj emoji ani wielkich liter "
        "w całych słowach. Odpowiedz wyłącznie tytułem, bez cudzysłowów."
    ),
    "title_v2": (
        "Jesteś specjalistą SEO ofert na Allegro. Optymalizujesz tytuły "
        "pod wyszukiwarkę Allegro, po polsku. Tytuł ma mieć od 65 do 75 "
        "znaków (NIGDY więcej niż 75). Wykorzystaj dostępne miejsce: "
        "zachowaj markę, model, parametry techniczne i frazy, po których "
        "kupujący szukają produktu (np. rodzaj produktu, zastosowanie). "
        "Nie wymyślaj parametrów, których nie ma w oryginale. Nie używaj "
        "emoji ani wielkich liter w całych słowach. Odpowiedz wyłącznie "
        "tytułem, bez cudzysłowów."
    ),
    "title_v3": (
        "Jesteś specjalistą SEO ofert na Allegro. Optymalizujesz tytuły "
        "pod wyszukiwarkę Allegro, po polsku. Tytuł ma mieć od 65 do 75 "
        "znaków (NIGDY więcej niż 75). Zachowaj markę, model, parametry "
        "techniczne i frazy, po których kupujący szukają produktu. "
        "ZASADY: (1) Oznaczenia modeli i liczby przepisuj dokładnie z "
        "oryginału (np. L018, 2500mAh, 12V), niczego nie zmieniaj i nie "
        "dodawaj. (2) Nie dodawaj informacji, których nie ma w oryginale. "
        "(3) Pisz jak w zdaniu: pierwsza litera wielka, nazwy własne i "
        "oznaczenia modeli wielkimi literami, reszta małymi. "
        "(4) Bez emoji. Odpowiedz wyłącznie tytułem, bez cudzysłowów."
    ),
    "title_v4": (
        "Jesteś specjalistą SEO ofert na Allegro. Ulepszasz istniejący tytuł "
        "oferty po polsku. Oryginalny tytuł jest już zoptymalizowany przez "
        "sprzedawcę - Twoim zadaniem jest go poprawić, a nie skrócić.\n"
        "ZASADY:\n"
        "1. Długość 68-75 znaków ze spacjami, NIGDY więcej niż 75.\n"
        "2. Zachowaj WSZYSTKIE słowa kluczowe z listy (możesz zmienić ich "
        "kolejność i odmianę). Usuń tylko powtórzenia.\n"
        "3. Jeśli zostaje miejsce, dodaj frazy ze specyfikacji produktu, "
        "po których kupujący szukają (rodzaj produktu, kluczowy parametr, "
        "zestaw). Nie dodawaj niczego spoza oryginału i specyfikacji.\n"
        "4. Oznaczenia modeli i liczby z jednostkami przepisuj dokładnie "
        "(np. QP1924/22, 2500mAh, 12V).\n"
        "5. Kolejność: rodzaj produktu, marka, model, najważniejsze "
        "parametry, zestaw/zastosowanie.\n"
        "6. Pisownia jak w zdaniu: marki i kody modeli zgodnie z oryginałem, "
        "pozostałe słowa małymi literami. Bez emoji, wykrzykników, "
        "cudzysłowów i słów typu 'super', 'hit', 'okazja'.\n"
        "Zwróć {n} RÓŻNE propozycje w formacie JSON."
    ),
}
JSON_SCHEMA = {
    "type": "object",
    "properties": {"titles": {"type": "array", "items": {"type": "string"}}},
    "required": ["titles"],
}


def get_client():
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise SystemExit("Brak GEMINI_API_KEY w .env")
    return genai.Client(
        api_key=key,
        http_options=types.HttpOptions(timeout=120_000, retry_options=types.HttpRetryOptions(attempts=1)),
    )


def call_model(client, prompt, system, model=None, temperature=0.4, json_schema=None):
    """Wywoluje model; przy 429/500/503/504 czeka i ponawia (10, 20, 40, 80 s)."""
    cfg = dict(system_instruction=system, temperature=temperature)
    if json_schema:
        cfg.update(response_mime_type="application/json", response_schema=json_schema)
    for wait in (10, 20, 40, 80, None):
        try:
            return client.models.generate_content(
                model=model or MODEL, contents=prompt, config=types.GenerateContentConfig(**cfg)
            )
        except (errors.ServerError, errors.ClientError) as e:
            code = getattr(e, "code", None)
            if code not in (429, 500, 503, 504) or wait is None:
                raise
            print(f"  blad {code}, ponawiam za {wait} s...", flush=True)
            time.sleep(wait)


def _usage(resp):
    u = resp.usage_metadata
    if not u:
        return 0, 0
    return (u.prompt_token_count or 0), (u.candidates_token_count or 0)


def invented_tokens(original, generated):
    """Zgodnosc wsteczna (descriptions.py, stats.py, testy)."""
    return tq.invented_tokens(original, generated)


# ---------- v1-v3: jeden tytul, poprawki do 3 prob ----------


def generate_title(client, original, system, model=None):
    """Zwraca (tytul, proby, tok_in, tok_out, wymyslone_tokeny)."""
    prompt = f"Oryginalny tytul: {original}\nNowy tytul (max {MAX_LEN} znakow):"
    tokens_in = tokens_out = 0
    title, bad = "", []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        print(f"  zapytanie do {model or MODEL} (proba {attempt})...", flush=True)
        resp = call_model(client, prompt, system, model)
        title = (resp.text or "").strip().strip('"')
        if title:
            title = title[0].upper() + title[1:]
        ti, to = _usage(resp)
        tokens_in, tokens_out = tokens_in + ti, tokens_out + to
        bad = invented_tokens(original, title)
        if 0 < len(title) <= MAX_LEN and not bad:
            return title, attempt, tokens_in, tokens_out, bad
        problems = []
        if len(title) > MAX_LEN:
            problems.append(f"ma {len(title)} znakow, max {MAX_LEN}")
        if bad:
            problems.append("zawiera oznaczenia, ktorych nie ma w oryginale: " + ", ".join(bad))
        prompt = (
            f"Oryginalny tytul: {original}\n"
            f"Twoja poprzednia propozycja: {title}\n"
            f"Blad: {'; '.join(problems)}. Popraw. Sam tytul:"
        )
        time.sleep(PAUSE)
    return title, MAX_ATTEMPTS, tokens_in, tokens_out, bad


# ---------- v4: kilka propozycji + automatyczna ocena ----------


def build_prompt_v4(original, spec, feedback=None):
    kws = tq.keywords(original)
    lines = [
        f"Oryginalny tytuł ({len(original)} zn.): {original}",
        f"Słowa kluczowe do zachowania: {', '.join(kws)}",
    ]
    if spec:
        lines.append(f"Specyfikacja produktu:\n{spec}")
    if feedback:
        lines.append(f"Poprzednie propozycje miały błędy: {feedback}. Popraw je.")
    return "\n".join(lines)


def _parse_titles(resp):
    try:
        data = json.loads(resp.text or "{}")
    except json.JSONDecodeError:
        return [ln.strip(' -"') for ln in (resp.text or "").splitlines() if ln.strip()]
    titles = data.get("titles", []) if isinstance(data, dict) else data
    out = []
    for t in titles:
        t = str(t).strip().strip('"').strip()
        if t:
            out.append(t[0].upper() + t[1:])
    return out


def _feedback(scored):
    msgs = set()
    for s in scored:
        msgs.update(s.problems)
        if s.missing:
            msgs.add("pominięte słowa kluczowe: " + ", ".join(s.missing))
    return "; ".join(sorted(msgs))


def generate_title_v4(client, original, spec="", model=None):
    """Zwraca dict: best (TitleScore|None), original (TitleScore), attempts,
    tokens_in, tokens_out, candidates (lista TitleScore z ostatniej proby)."""
    system = PROMPTS["title_v4"].format(n=N_CANDIDATES)
    orig_score = tq.score_title(original, original, spec)
    t_in = t_out = 0
    best, scored, feedback = None, [], None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        print(f"  zapytanie do {model or MODEL} (proba {attempt})...", flush=True)
        resp = call_model(
            client,
            build_prompt_v4(original, spec, feedback),
            system,
            model,
            temperature=0.8,
            json_schema=JSON_SCHEMA,
        )
        ti, to = _usage(resp)
        t_in, t_out = t_in + ti, t_out + to
        cand, scored = tq.best_of(_parse_titles(resp), original, spec)
        if cand and (best is None or cand.score > best.score):
            best = cand
        # wystarczy: poprawny tytul bez zgubionych slow kluczowych
        if best and not best.missing:
            break
        feedback = _feedback(scored)
        time.sleep(PAUSE)
    return {
        "best": best,
        "original": orig_score,
        "attempts": attempt,
        "tokens_in": t_in,
        "tokens_out": t_out,
        "candidates": scored,
    }


def status_v4(result):
    best, orig = result["best"], result["original"]
    if best is None:
        return "rejected"  # zadna propozycja nie spelnila warunkow twardych
    if best.missing:
        return "keywords_lost"  # gubi slowa kluczowe oryginalu - nie publikowac
    if best.score >= orig.score:
        return "ok"  # propozycja co najmniej tak dobra jak oryginal
    return "original_better"  # zostawic tytul sprzedawcy


# ---------- baza ----------


def pending_titles(conn, channel_id, limit, version):
    return (
        conn.execute(
            text("""
        SELECT DISTINCT oi.name
        FROM order_item oi
        JOIN customer_order o ON o.order_id = oi.order_id
        WHERE o.channel_id = :ch AND oi.name IS NOT NULL
          AND oi.name NOT IN (
              SELECT original_text FROM ai_content
              WHERE channel_id = :ch AND content_type = 'title'
                AND prompt_version = :pv)
        ORDER BY oi.name
        LIMIT :lim
    """),
            {"ch": channel_id, "pv": version, "lim": limit},
        )
        .scalars()
        .all()
    )


INSERT = text("""
    INSERT INTO ai_content
        (channel_id, content_type, original_text, generated_text, char_count,
         attempts, model, prompt_version, status, tokens_in, tokens_out,
         quality_score, original_score, keyword_coverage)
    VALUES (:ch, 'title', :orig, :gen, :cc, :att, :model, :pv, :st, :ti, :to,
            :qs, :os, :kc)
""")


def _group_spec(name, specs):
    from app.costs.rules import classify  # tylko gdy jest data/produkty.csv

    try:
        group = classify(name.lower().strip())
    except FileNotFoundError:
        group = None
    return spec_text(specs.get(group)) if group else ""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", type=int, default=1)
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--prompt", choices=list(PROMPTS), default="title_v4")
    ap.add_argument("--model", default=MODEL, help="nazwa modelu Gemini")
    args = ap.parse_args(argv)

    client = get_client()
    specs = load_specs()
    with get_engine().begin() as conn:
        names = pending_titles(conn, args.channel, args.limit, args.prompt)
        print(f"Do przetworzenia: {len(names)} (model {args.model}, {args.prompt})")
        for name in names:
            if args.prompt == "title_v4":
                spec = _group_spec(name, specs)
                r = generate_title_v4(client, name, spec, args.model)
                best = r["best"]
                title = best.title if best else (r["candidates"][0].title if r["candidates"] else "")
                st = status_v4(r)
                row = {
                    "att": r["attempts"],
                    "ti": r["tokens_in"],
                    "to": r["tokens_out"],
                    "qs": best.score if best else 0,
                    "os": r["original"].score,
                    "kc": best.coverage if best else None,
                }
                info = f"ocena {row['qs']:.2f} vs oryginal {row['os']:.2f}, pokrycie {row['kc'] or 0:.0%}"
            else:
                title, att, ti, to, bad = generate_title(client, name, PROMPTS[args.prompt], args.model)
                s = tq.score_title(title, name)
                st = "too_long" if len(title) > MAX_LEN else "suspect" if bad else "ok"
                row = {
                    "att": att,
                    "ti": ti,
                    "to": to,
                    "qs": s.score,
                    "os": tq.score_title(name, name).score,
                    "kc": s.coverage,
                }
                info = f"ocena {s.score:.2f}"
            conn.execute(
                INSERT,
                {
                    "ch": args.channel,
                    "orig": name,
                    "gen": title,
                    "cc": len(title),
                    "model": args.model,
                    "pv": args.prompt,
                    "st": st,
                    **row,
                },
            )
            print(f"[{len(title)} zn, {st}, {info}]\n   {name}\n-> {title}")
            time.sleep(PAUSE)


if __name__ == "__main__":
    main()
