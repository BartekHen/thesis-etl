-- 03: rentownosc zamowien (widok v_order_profit) - wersja z korektami z 20.12.2026
-- Uruchomienie: python -m app.cli init-db  (wymaga sql/09_returns_costs.sql)
--
-- Zysk ze sprzedazy = przychod netto - koszt zakupu - oplaty platformy (netto).
-- Korekty wzgledem wersji z 10.12.2026:
--  1) zwroty konsumenckie (order_return): przychod pomniejszony o wartosc
--     zwroconych sztuk, koszt zakupu cofniety (towar wraca na stan),
--     prowizje zwrocone przez Allegro sa juz w oplatach (grupa refund);
--     wariant bez odzyskania towaru: kolumna profit_net_no_recovery,
--  2) oplacone zamowienia anulowane przez sprzedawce (status zamowienia
--     READY_FOR_PROCESSING, ale fulfillment.status = CANCELLED) pominiete
--     tak jak zamowienia anulowane - kupujacy dostal zwrot pieniedzy,
--  3) koszt zakupu wedlug daty sprzedazy (product_cost_history, gdy jest wpis),
--  4) zysk liczony z zaokraglonych skladnikow - tabele sumuja sie co do grosza.

CREATE TABLE IF NOT EXISTS product_cost (
    product_key   text PRIMARY KEY,
    unit_cost_net numeric(12,2) NOT NULL,
    vat_rate      numeric(4,2) NOT NULL DEFAULT 0.23
);
ALTER TABLE product_cost ADD COLUMN IF NOT EXISTS product_group text;
ALTER TABLE product_cost ADD COLUMN IF NOT EXISTS cost_source   text;

-- koszt i zwroty kazdej pozycji zamowienia
CREATE OR REPLACE VIEW v_item_cost AS
SELECT oi.item_id,
       oi.order_id,
       lower(trim(oi.name))                                   AS product_key,
       oi.quantity,
       oi.unit_price,
       LEAST(COALESCE(r.returned_qty, 0), oi.quantity)        AS returned_qty,
       COALESCE(h.unit_cost_net, pc.unit_cost_net)            AS unit_cost_net,
       COALESCE(h.cost_source, pc.cost_source)                AS cost_source,
       pc.product_group
FROM order_item oi
JOIN customer_order co     ON co.order_id = oi.order_id
LEFT JOIN product_cost pc  ON pc.product_key = lower(trim(oi.name))
LEFT JOIN LATERAL (
    SELECT ph.unit_cost_net, ph.cost_source
    FROM product_cost_history ph
    WHERE ph.product_group = pc.product_group
      AND ph.valid_from <= (co.ordered_at AT TIME ZONE 'Europe/Warsaw')::date
    ORDER BY ph.valid_from DESC
    LIMIT 1
) h ON true
LEFT JOIN LATERAL (
    SELECT sum(r.quantity) AS returned_qty
    FROM order_return r
    WHERE r.order_id = oi.order_id
      AND r.offer_external_id IS NOT DISTINCT FROM oi.offer_external_id
) r ON true;

CREATE OR REPLACE VIEW v_order_profit AS
WITH params AS (
    SELECT 1.23::numeric AS vat,
           1.23::numeric AS fee_div
),
items AS (
    SELECT order_id,
           sum(quantity * unit_cost_net)                    AS cogs_all,
           sum(returned_qty * unit_cost_net)                AS returned_cogs,
           sum(returned_qty * unit_price)                   AS returned_gross,
           count(*) FILTER (WHERE unit_cost_net IS NULL)    AS missing_cost_items
    FROM v_item_cost
    GROUP BY order_id
),
fees AS (
    SELECT f.order_id, sum(f.amount) AS fees_signed
    FROM fee f
    JOIN fee_type t ON t.type_id = f.fee_type
    -- invoice_estimate: szacunek z miesiecznych faktur dla zamowien 2025 bez oplat z API (app/etl/fee_estimate.py)
    WHERE t.fee_group IN ('commission', 'shipping', 'refund', 'invoice_estimate')
      AND f.order_id IS NOT NULL
    GROUP BY f.order_id
),
base AS (
    SELECT co.order_id,
           co.channel_id,
           co.ordered_at,
           round((co.total_amount - COALESCE(i.returned_gross, 0)) / p.vat, 2) AS revenue_net,
           round(COALESCE(i.cogs_all, 0) - COALESCE(i.returned_cogs, 0), 2)    AS cogs_net,
           round(-COALESCE(fe.fees_signed, 0) / p.fee_div, 2)                  AS fees_net,
           COALESCE(i.missing_cost_items, 0)                                   AS missing_cost_items,
           round(COALESCE(i.returned_gross, 0) / p.vat, 2)                     AS returned_net,
           round(COALESCE(i.returned_cogs, 0), 2)                              AS returned_cogs_net
    FROM customer_order co
    CROSS JOIN params p
    LEFT JOIN items i  ON i.order_id  = co.order_id
    LEFT JOIN fees  fe ON fe.order_id = co.order_id
    -- statusy anulowania: Allegro 'CANCELLED', Empik/Mirakl 'CANCELED' i 'REFUSED'
    WHERE co.status NOT IN ('CANCELLED', 'CANCELED', 'REFUSED')
      -- oplacone, ale anulowane przez sprzedawce (Allegro)
      AND COALESCE(co.raw_payload -> 'fulfillment' ->> 'status', '') <> 'CANCELLED'
)
SELECT order_id,
       channel_id,
       ordered_at,
       revenue_net,
       cogs_net,
       fees_net,
       revenue_net - cogs_net - fees_net                      AS profit_net,
       missing_cost_items,
       returned_net,
       returned_cogs_net,
       revenue_net - cogs_net - fees_net - returned_cogs_net  AS profit_net_no_recovery
FROM base;
