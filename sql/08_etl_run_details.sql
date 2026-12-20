-- 08: szczegoly przebiegu ETL (app/etl/runner.py)
-- Idempotentne - mozna uruchomic na istniejacej bazie:
--   Get-Content sql\08_etl_run_details.sql | docker exec -i thesis_db psql -U thesis -d ecommerce

ALTER TABLE etl_run ADD COLUMN IF NOT EXISTS window_from   timestamptz;  -- poczatek okna pobierania
ALTER TABLE etl_run ADD COLUMN IF NOT EXISTS rows_read     integer;      -- rekordy odczytane z API/CSV
ALTER TABLE etl_run ADD COLUMN IF NOT EXISTS rows_inserted integer;      -- nowe wiersze
ALTER TABLE etl_run ADD COLUMN IF NOT EXISTS rows_updated  integer;      -- zaktualizowane wiersze
ALTER TABLE etl_run ADD COLUMN IF NOT EXISTS retries       integer;      -- ponowienia zapytan HTTP
ALTER TABLE etl_run ADD COLUMN IF NOT EXISTS error_code    text;         -- np. api, auth, rate_limit, network, locked

CREATE INDEX IF NOT EXISTS etl_run_last_ok
    ON etl_run (channel_id, entity, started_at DESC) WHERE status = 'ok';
