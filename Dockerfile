# Obraz aplikacji (ETL, CLI, testy). Baza dziala w osobnym kontenerze `db`.
# Budowa i uzycie:  docker compose --profile app run --rm app python -m app.cli status
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY sql ./sql
COPY demo ./demo
COPY tests ./tests
COPY pytest.ini pyproject.toml ./

# bez uprawnien root
RUN useradd --create-home appuser
USER appuser

CMD ["python", "-m", "app.cli", "--help"]
