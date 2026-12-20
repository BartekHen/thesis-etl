-- 05: rentownosc pozycji zamowien (widok v_item_profit, do Power BI)
-- Uruchomienie: python -m app.cli init-db  (po sql/03_profit.sql)
-- Potem: python -m app.cli costs  (wypelnia product_group i cost_source)

ALTER TABLE product_cost ADD COLUMN IF NOT EXISTS product_group text;
ALTER TABLE product_cost ADD COLUMN IF NOT EXISTS cost_source   text;  -- faktury_aliexpress / deklaracja / break_even

-- Przychod (przed zwrotami) i oplaty zamowienia dzielone na pozycje proporcjonalnie
-- do ich wartosci; zwrot pomniejsza przychod i koszt tej pozycji, ktorej dotyczy.
-- Anulowane zamowienia pomija juz v_order_profit.
CREATE OR REPLACE VIEW v_item_profit AS
WITH it AS (
    SELECT ic.*,
           oi.name                                                     AS product_name,
           ic.quantity * ic.unit_price                                 AS val,
           sum(ic.quantity * ic.unit_price) OVER (PARTITION BY ic.order_id) AS order_val
    FROM v_item_cost ic
    JOIN order_item oi ON oi.item_id = ic.item_id
),
calc AS (
    SELECT it.item_id,
           it.order_id,
           v.channel_id,
           v.ordered_at,
           it.product_key,
           it.product_name,
           COALESCE(it.product_group, 'brak')                          AS product_group,
           it.cost_source,
           it.quantity,
           round((v.revenue_net + v.returned_net) * it.val / NULLIF(it.order_val, 0)
                 - it.returned_qty * it.unit_price / 1.23, 2)          AS revenue_net,
           round(v.fees_net * it.val / NULLIF(it.order_val, 0), 2)     AS fees_net,
           round((it.quantity - it.returned_qty) * COALESCE(it.unit_cost_net, 0), 2) AS cogs_net,
           it.returned_qty
    FROM it
    JOIN v_order_profit v ON v.order_id = it.order_id
)
SELECT item_id,
       order_id,
       channel_id,
       ordered_at,
       product_key,
       product_name,
       product_group,
       cost_source,
       quantity,
       revenue_net,
       fees_net,
       cogs_net,
       revenue_net - fees_net - cogs_net                               AS profit_net,
       returned_qty
FROM calc;

-- Kontrola: suma zysku z pozycji = suma zysku z zamowien (roznica tylko z zaokraglen)
SELECT (SELECT round(sum(profit_net), 0) FROM v_item_profit)  AS zysk_pozycje,
       (SELECT round(sum(profit_net), 0) FROM v_order_profit) AS zysk_zamowienia;
