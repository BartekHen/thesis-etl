-- Testy do rozdzialu 6 (WF-2, WF-3, WF-7, WN-3, WN-4). Miesiac testowy: czerwiec 2026.
-- Uruchom: Get-Content sql\testy_wf.sql | docker exec -i thesis_db psql -U thesis -d ecommerce > wynik_testy.txt
-- (wynik_testy.txt nie trafia do repo: wzorzec wynik_*.txt w .gitignore)

\echo '=== WF-2: liczba zamowien w czerwcu 2026 per kanal i status (porownaj z panelem Allegro/Empik) ==='
SELECT channel_id, status, count(*) AS zamowien, sum(total_amount) AS suma_brutto
FROM customer_order
WHERE ordered_at AT TIME ZONE 'Europe/Warsaw' >= '2026-06-01'
  AND ordered_at AT TIME ZONE 'Europe/Warsaw' <  '2026-07-01'
GROUP BY ROLLUP (channel_id, status)
ORDER BY channel_id, status;

\echo '=== WF-2: duplikaty zamowien (oczekiwane 0 wierszy) ==='
SELECT channel_id, external_id, count(*)
FROM customer_order GROUP BY 1, 2 HAVING count(*) > 1;

\echo '=== WF-3: oplaty Allegro zaksiegowane w czerwcu 2026 per kanal i grupa (porownaj z panelem: Moje Allegro > Rozliczenia) ==='
SELECT f.channel_id, COALESCE(t.fee_group, 'BEZ GRUPY') AS grupa,
       count(*) AS operacji, sum(f.amount) AS suma_brutto
FROM fee f LEFT JOIN fee_type t ON t.type_id = f.fee_type
WHERE f.channel_id IN (1, 2) AND f.fee_type <> 'FV_SZAC'
  AND f.booked_at AT TIME ZONE 'Europe/Warsaw' >= '2026-06-01'
  AND f.booked_at AT TIME ZONE 'Europe/Warsaw' <  '2026-07-01'
GROUP BY ROLLUP (f.channel_id, grupa)
ORDER BY 1, 2;

\echo '=== WF-3: oplaty prowizyjne bez przypisanego zamowienia (oczekiwane 0 lub wyjasnione) ==='
SELECT f.channel_id, count(*) AS bez_zamowienia, sum(f.amount) AS suma
FROM fee f JOIN fee_type t ON t.type_id = f.fee_type
WHERE t.fee_group IN ('commission', 'shipping') AND f.order_id IS NULL
GROUP BY 1;

\echo '=== WF-7: 3 zamowienia do recznego przeliczenia zysku (po jednym z kanalu, najwyzsza kwota w czerwcu 2026) ==='
WITH pick AS (
    SELECT DISTINCT ON (channel_id) order_id
    FROM customer_order
    WHERE status NOT IN ('CANCELLED', 'CANCELED', 'REFUSED')
      AND ordered_at AT TIME ZONE 'Europe/Warsaw' >= '2026-06-01'
      AND ordered_at AT TIME ZONE 'Europe/Warsaw' <  '2026-07-01'
    ORDER BY channel_id, total_amount DESC
)
SELECT co.channel_id, co.external_id, co.total_amount AS brutto,
       oi.name, oi.quantity, oi.unit_price, pc.unit_cost_net AS koszt_szt_netto
FROM pick JOIN customer_order co USING (order_id)
JOIN order_item oi USING (order_id)
LEFT JOIN product_cost pc ON pc.product_key = lower(trim(oi.name))
ORDER BY co.channel_id;

\echo '--- oplaty tych zamowien ---'
WITH pick AS (
    SELECT DISTINCT ON (channel_id) order_id
    FROM customer_order
    WHERE status NOT IN ('CANCELLED', 'CANCELED', 'REFUSED')
      AND ordered_at AT TIME ZONE 'Europe/Warsaw' >= '2026-06-01'
      AND ordered_at AT TIME ZONE 'Europe/Warsaw' <  '2026-07-01'
    ORDER BY channel_id, total_amount DESC
)
SELECT co.channel_id, co.external_id, f.fee_type, t.fee_group, f.amount
FROM pick JOIN customer_order co USING (order_id)
JOIN fee f ON f.order_id = co.order_id
LEFT JOIN fee_type t ON t.type_id = f.fee_type
ORDER BY co.channel_id, f.fee_type;

\echo '--- wynik widoku dla tych zamowien (porownaj z recznym: brutto/1,23 - koszt - oplaty/1,23) ---'
WITH pick AS (
    SELECT DISTINCT ON (channel_id) order_id
    FROM customer_order
    WHERE status NOT IN ('CANCELLED', 'CANCELED', 'REFUSED')
      AND ordered_at AT TIME ZONE 'Europe/Warsaw' >= '2026-06-01'
      AND ordered_at AT TIME ZONE 'Europe/Warsaw' <  '2026-07-01'
    ORDER BY channel_id, total_amount DESC
)
SELECT v.* FROM v_order_profit v JOIN pick USING (order_id) ORDER BY v.channel_id;

\echo '=== WF-7: zgodnosc widokow (roznica tylko z zaokraglen) ==='
SELECT (SELECT round(sum(profit_net), 0) FROM v_item_profit)  AS zysk_pozycje,
       (SELECT round(sum(profit_net), 0) FROM v_order_profit) AS zysk_zamowienia;

\echo '=== WN-3: dane osobowe w bazie (oczekiwane 0 we wszystkich kolumnach) ==='
SELECT count(*) FILTER (WHERE raw_payload::text ~ '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}') AS z_emailem,
       count(*) FILTER (WHERE raw_payload ? 'buyer')                       AS z_kupujacym,
       count(*) FILTER (WHERE raw_payload -> 'delivery' ? 'address')       AS z_adresem,
       count(*) FILTER (WHERE raw_payload ? 'invoice')                     AS z_faktura
FROM customer_order;

\echo '=== WN-4: migawka do testu idempotentnosci (uruchom ETL drugi raz i porownaj) ==='
SELECT (SELECT count(*) FROM customer_order) AS zamowien,
       (SELECT count(*) FROM order_item)     AS pozycji,
       (SELECT count(*) FROM fee)            AS oplat,
       (SELECT sum(total_amount) FROM customer_order) AS suma_zamowien,
       (SELECT sum(amount) FROM fee)         AS suma_oplat;
