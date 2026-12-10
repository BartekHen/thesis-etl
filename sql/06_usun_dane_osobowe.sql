-- 06: usuniecie z zapisanych zamowien pol, ktore zawieraly dane osobowe
-- (wykryte testem WN-3, 10.12.2026; od tej daty usuwa je juz funkcja sanitize w ETL).
-- Idempotentne - mozna uruchomic wielokrotnie.
-- Uruchomienie: docker exec -i thesis_db psql -U thesis -d ecommerce < sql/06_usun_dane_osobowe.sql

UPDATE customer_order co
SET raw_payload = co.raw_payload - 'messageToSeller' - 'note'
FROM channel ch
WHERE ch.channel_id = co.channel_id AND ch.platform = 'allegro'
  AND (co.raw_payload ? 'messageToSeller' OR co.raw_payload ? 'note');

UPDATE customer_order co
SET raw_payload = co.raw_payload - 'order_additional_fields'
FROM channel ch
WHERE ch.channel_id = co.channel_id AND ch.platform = 'empik'
  AND co.raw_payload ? 'order_additional_fields';
