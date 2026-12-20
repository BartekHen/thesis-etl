# ThesisETL – multichannel e-commerce analytics with GenAI

[![tests](https://github.com/BartekHen/thesis-etl/actions/workflows/tests.yml/badge.svg)](https://github.com/BartekHen/thesis-etl/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Power BI](https://img.shields.io/badge/Power%20BI-dashboard-F2C811?logo=powerbi&logoColor=black)
![Gemini](https://img.shields.io/badge/Google%20Gemini-GenAI-8E75B2?logo=googlegemini&logoColor=white)

End-to-end system that pulls sales data from **two Allegro accounts and Empik Marketplace**,
calculates the **real net profit of every order** (revenue − purchase cost − marketplace fees)
and helps write better offer titles with **Google Gemini** and an automatic quality check.

Built for my own e-commerce business as my engineering thesis at Wrocław University of Science
and Technology: *„Projekt i implementacja systemu automatyzacji i analizy wielokanałowej sprzedaży
e-commerce z wykorzystaniem generatywnej sztucznej inteligencji”*.

> The repository contains **demo data** (fictional products and numbers), so you can run the whole
> pipeline, the tests and the dashboard without marketplace accounts.

![Dashboard – overview](docs/img/dashboard-overview.png)

## What it does

| | |
|---|---|
| **ETL** | Orders, offers and billing entries from the Allegro REST API (OAuth 2.0 device flow, incremental, idempotent upserts) and orders + commissions from Empik (Mirakl API). Historical Allegro data imported from CSV exports. |
| **Profit model** | Purchase costs assigned to products by rules kept in a CSV file (no code change for a new product), optionally with a cost history by date; SQL views `v_order_profit` and `v_item_profit` split revenue and fees down to order items and correct the result for customer returns and paid orders cancelled by the seller. |
| **Reliability** | One CLI (`python -m app.cli`), HTTP retries with back-off for 429/5xx, structured logs without secrets, a lock against parallel ETL runs, a detailed run log (`etl_run`), versioned DB migrations and data-quality checks. |
| **GenAI** | Gemini proposes offer titles and descriptions using the original title plus product specs. Every proposal is scored automatically (keyword coverage, Allegro's 75-character limit, invented parameters, readability) and compared with the seller's original title. |
| **Dashboard** | Power BI report: overview and seasonality, channels, products, AI proposals; data source switchable with two parameters (`Serwer`, `BazaDanych`). |
| **Privacy & safety** | Read-only API scopes, buyer personal data removed before saving, secrets outside the repo; all checked by automated tests. |

## Architecture

```mermaid
flowchart LR
    A[Allegro REST API<br/>2 accounts] --> E[ETL · Python]
    B[Empik / Mirakl API] --> E
    C[Allegro CSV exports<br/>2025 history] --> E
    E --> D[(PostgreSQL 16<br/>Docker)]
    K[produkty.csv<br/>purchase costs] --> P[Cost assignment]
    P --> D
    D --> V[SQL views<br/>v_order_profit · v_item_profit]
    V --> BI[Power BI dashboard]
    D --> G[Gemini · titles & descriptions]
    G --> Q[Quality gate<br/>title_quality.py]
    Q --> D
```

## Tech stack

Python (requests, pandas, SQLAlchemy, google-genai) · PostgreSQL 16 in Docker · SQL views ·
Power BI (PBIP project, TMDL model) · pytest + pytest-cov · Ruff · mypy · Gitleaks · GitHub Actions.

## AI titles: why a quality gate

The first prompt versions received only the seller's title and asked the model to "optimise" it.
Measured on 50 real offers, the model **shortened good titles and dropped search keywords**:

| prompt | input | avg. length | keywords kept | better than original |
|---|---|---|---|---|
| `title_v2` | title only | 63 chars | 86% | 40% |
| `title_v3` | title only | 58 chars | 80% | 14% |
| `title_v4` | title + product specs + keyword list, 3 candidates, automatic scoring | *see `python -m app.ai.evaluate`* | | |

`title_v4` keeps every keyword of the original, may add phrases from the product specification
(e.g. "HEPA filter") and is stored only when it scores at least as well as the original;
otherwise the status says `original_better` or `keywords_lost`. Proposals are never published
automatically – the system has read-only access to the marketplaces.

## Quick start (demo data)

Requirements: Docker, Python 3.12+.

```powershell
git clone https://github.com/BartekHen/thesis-etl.git
cd thesis-etl
copy .env.example .env            # Linux/macOS: cp .env.example .env
docker compose up -d              # PostgreSQL 16
python -m venv venv
.\venv\Scripts\Activate.ps1       # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
python -m app.cli init-db         # schema, views, migrations
python -m app.cli demo            # fictional shop, no API keys needed
python -m app.cli validate        # configuration + data-quality checks
python -m pytest -v
```

Expected demo result: 3616 orders, net revenue 1 307 731 PLN, profit 204 753 PLN (15.7%).

Dashboard: open the Power BI project, then *Transform data → Edit parameters* and set
`Serwer = localhost`, `BazaDanych = ecommerce_demo`, refresh.

## Running with real marketplace data

1. Fill in `.env` (Allegro client id/secret, Empik API key, Gemini API key).
2. Authorise each Allegro account once: `python -m app.auth --channel 1`
3. Schema and fee types: `python -m app.cli init-db`, `python -m app.etl.fee_types --channel 1`
4. Purchase costs: copy `app/costs/produkty.example.csv` to `data/produkty.csv` and fill in costs
   (optional cost history: `app/costs/koszty_historia.example.csv` → `data/koszty_historia.csv`).
5. Everything at once – orders, fees, offers, returns for each Allegro account, Empik orders,
   cost assignment:
   ```powershell
   python -m app.cli sync --all      # or: --source allegro / --source empik
   python -m app.cli status          # last ETL run per channel
   python -m app.cli validate        # data-quality checks, exit code 1 on a problem
   ```
6. AI titles: `python -m app.cli ai titles --limit 10`, prompt comparison: `python -m app.cli ai evaluate`.
7. Daily run (Windows Task Scheduler): `.\scripts\zaplanuj_synchronizacje.ps1` (logs in `logs/`).
8. App in Docker instead of a local venv: `docker compose --profile app run --rm app python -m app.cli status`.

Historical 2025 data (API keeps 12 months): `python -m app.etl.allegro_csv --channel 1 data/allegro_csv/konto_1`,
fee estimate from monthly invoices: `python -m app.etl.fee_estimate`, its accuracy check:
`python -m app.analysis.fee_backtest`.

## Tests

`python -m pytest -v` – unit tests (no database, no internet) and database tests on the views.
They check, among others: profit per item equals profit per order, an independent recalculation
of every order's profit, returns and cancellations, cost history, HTTP retries (429, 5xx, timeout,
invalid JSON) on a local test server, the ETL lock, resuming after a failure without gaps or
duplicates, no buyer e-mails/addresses in the database, read-only API usage, no secrets in the
Git history, and the AI quality gate.

```powershell
ruff check app tests demo; ruff format --check app tests demo   # style
mypy                                                            # types (core modules)
python -m pytest --cov=app --cov-report=term-missing            # tests + coverage
```

GitHub Actions runs lint, mypy, Gitleaks, migrations on an empty database, the demo load,
the data checks, the tests with coverage and the Docker build on every push.

## Project structure

| Path | Contents |
|---|---|
| `app/cli.py`, `app/pipeline.py` | command-line interface, full synchronisation pipeline |
| `app/config.py`, `app/logging_config.py`, `app/exceptions.py` | `.env` validation, logging with secret masking, error types |
| `app/migrate.py`, `app/checks.py` | versioned SQL migrations (`schema_migrations`), data-quality checks |
| `app/auth.py`, `app/http.py`, `app/db.py` | Allegro OAuth device flow and token refresh, HTTP client with retries, DB connection |
| `app/etl/` | Allegro orders, offers, fees, returns, fee types; Empik orders; CSV import; fee estimates from invoices; `runner.py` – run log and lock |
| `app/analysis/` | experiments, e.g. accuracy of the invoice-based fee estimate (MAE, WAPE) |
| `app/costs/` | product-to-group rules and purchase costs from CSV, cost assignment, profit by group |
| `app/ai/` | Gemini titles and descriptions, `title_quality.py` (scoring), `evaluate.py` (prompt comparison) |
| `sql/` | schema, fee groups, profit views, AI table, control queries |
| `demo/load_demo.py` | fictional shop with three sales channels for demo and CI |
| `tests/` | pytest suite |
| `scripts/` | Windows Task Scheduler setup and the daily sync script |
| `Dockerfile`, `docker-compose.yml` | database and (optional) application containers |
| `diagramy/` | architecture, ERD and use-case diagrams (draw.io) |

## Opis po polsku

System do analizy rentowności sprzedaży na dwóch kontach Allegro i w Empik Marketplace:
pobiera zamówienia i opłaty przez API, przypisuje koszty zakupu z faktur, liczy zysk netto
na zamówienie i produkt (widoki SQL), pokazuje wyniki w Power BI i generuje propozycje tytułów
ofert modelem Gemini z automatyczną oceną jakości. Projekt powstał w ramach pracy inżynierskiej
na Politechnice Wrocławskiej. W repozytorium są wyłącznie dane demonstracyjne.

## Author

Bartosz Potoczny · [LinkedIn](https://www.linkedin.com/in/bartosz-potoczny) · henioszrub@gmail.com
