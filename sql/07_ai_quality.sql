-- 07: automatyczna ocena tresci AI (app/ai/title_quality.py, titles.py --prompt title_v4)
-- Uruchomienie na istniejacej bazie (idempotentne):
--   Get-Content sql\07_ai_quality.sql | docker exec -i thesis_db psql -U thesis -d ecommerce
ALTER TABLE ai_content ADD COLUMN IF NOT EXISTS quality_score    numeric(4,3);  -- ocena propozycji 0-1
ALTER TABLE ai_content ADD COLUMN IF NOT EXISTS original_score   numeric(4,3);  -- ta sama ocena dla oryginalu
ALTER TABLE ai_content ADD COLUMN IF NOT EXISTS keyword_coverage numeric(4,3);  -- czesc slow kluczowych oryginalu zachowana w propozycji
