-- 09: zwroty konsumenckie i historia kosztow zakupu
-- Idempotentne. Uruchomienie: python -m app.cli init-db
-- (albo: Get-Content sql\09_returns_costs.sql | docker exec -i thesis_db psql -U thesis -d ecommerce)

-- Zwroty: jedna pozycja = zwrot sztuk z jednej linii zamowienia.
-- Zrodla: eksport CSV Allegro (lineItems.returnsQuantity) oraz API Allegro
-- GET /order/customer-returns (app/etl/returns.py).
CREATE TABLE IF NOT EXISTS order_return (
    return_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    channel_id        bigint NOT NULL REFERENCES channel,
    order_id          bigint REFERENCES customer_order ON DELETE CASCADE,
    external_id       text NOT NULL,          -- id zwrotu z API albo <id zamowienia>:<id linii> z CSV
    offer_external_id text,
    quantity          integer NOT NULL CHECK (quantity > 0),
    status            text,
    returned_at       timestamptz,
    source            text NOT NULL,          -- allegro_csv / allegro_api
    raw_payload       jsonb,
    UNIQUE (channel_id, external_id)
);

-- Zwroty z historii 2025 (CSV) - sa juz w raw_payload zamowien
INSERT INTO order_return (channel_id, order_id, external_id, offer_external_id, quantity, status, source)
SELECT co.channel_id, co.order_id,
       co.external_id || ':' || COALESCE(li->>'id', li->'offer'->>'id'),
       li->'offer'->>'id',
       (li->>'returnsQuantity')::int,
       'RETURNED', 'allegro_csv'
FROM customer_order co
CROSS JOIN LATERAL jsonb_array_elements(co.raw_payload->'lineItems') li
WHERE co.raw_payload->>'source' = 'allegro_csv'
  AND COALESCE((li->>'returnsQuantity')::int, 0) > 0
ON CONFLICT (channel_id, external_id) DO UPDATE SET quantity = EXCLUDED.quantity;

-- Historia kosztow zakupu: koszt grupy obowiazujacy od danej daty
-- (data/koszty_historia.csv, wczytuje app/costs/assign_costs.py).
-- Brak wpisu = obowiazuje koszt z product_cost (jedna stawka dla grupy).
CREATE TABLE IF NOT EXISTS product_cost_history (
    product_group text NOT NULL,
    valid_from    date NOT NULL,
    unit_cost_net numeric(12,2) NOT NULL,
    cost_source   text,
    PRIMARY KEY (product_group, valid_from)
);
