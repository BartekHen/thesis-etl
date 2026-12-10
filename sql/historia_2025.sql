-- Podsumowanie po dolaczeniu historii 2025 (import CSV + szacunek oplat z faktur).
-- Uruchom: Get-Content sql\historia_2025.sql | docker exec -i thesis_db psql -U thesis -d ecommerce

\echo '1. Zamowienia (bez anulowanych) i okres danych per kanal'
SELECT channel_id,
       count(*)                                         AS zamowien,
       (min(ordered_at) AT TIME ZONE 'Europe/Warsaw')::date AS od,
       (max(ordered_at) AT TIME ZONE 'Europe/Warsaw')::date AS do_dnia
FROM v_order_profit
GROUP BY 1 ORDER BY 1;

\echo '2. Rok do roku - wszystkie kanaly, kwoty netto w zl'
WITH m AS (
    SELECT extract(year  FROM ordered_at AT TIME ZONE 'Europe/Warsaw')::int AS rok,
           extract(month FROM ordered_at AT TIME ZONE 'Europe/Warsaw')::int AS mies,
           revenue_net, profit_net
    FROM v_order_profit
)
SELECT mies,
       count(*)                  FILTER (WHERE rok = 2025) AS zam_2025,
       count(*)                  FILTER (WHERE rok = 2026) AS zam_2026,
       round(sum(revenue_net)    FILTER (WHERE rok = 2025)) AS przychod_2025,
       round(sum(revenue_net)    FILTER (WHERE rok = 2026)) AS przychod_2026,
       round(sum(profit_net)     FILTER (WHERE rok = 2025)) AS zysk_2025,
       round(sum(profit_net)     FILTER (WHERE rok = 2026)) AS zysk_2026
FROM m
GROUP BY mies ORDER BY mies;

\echo '3. Rentownosc per rok i kanal (marza = zysk / przychod netto)'
SELECT extract(year FROM ordered_at AT TIME ZONE 'Europe/Warsaw')::int AS rok,
       channel_id,
       count(*)                                        AS zamowien,
       round(sum(revenue_net))                         AS przychod,
       round(sum(cogs_net))                            AS koszt_towaru,
       round(sum(fees_net))                            AS oplaty,
       round(sum(profit_net))                          AS zysk,
       round(100 * sum(profit_net) / sum(revenue_net), 1) AS marza_proc,
       sum(missing_cost_items)                         AS pozycji_bez_kosztu
FROM v_order_profit
GROUP BY 1, 2 ORDER BY 1, 2;

\echo '4. Udzial oplat szacowanych z faktur (FV_SZAC) w oplatach Allegro, per rok'
SELECT extract(year FROM co.ordered_at AT TIME ZONE 'Europe/Warsaw')::int AS rok,
       round(-sum(f.amount) FILTER (WHERE f.fee_type = 'FV_SZAC') / 1.23)  AS szacowane_netto,
       round(-sum(f.amount) FILTER (WHERE f.fee_type <> 'FV_SZAC') / 1.23) AS z_api_netto
FROM fee f
JOIN fee_type t       ON t.type_id = f.fee_type
JOIN customer_order co ON co.order_id = f.order_id
WHERE t.fee_group IN ('commission', 'shipping', 'refund', 'invoice_estimate')
  AND co.channel_id IN (1, 2)
GROUP BY 1 ORDER BY 1;
