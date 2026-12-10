-- Diagnoza 3 testow, ktore nie przeszly (10.12.2026)
-- Uruchomienie: docker exec -i thesis_db psql -U thesis -d ecommerce < sql/diagnoza_testow.sql

\echo '=== 1. Typy oplat bez grupy ==='
SELECT f.fee_type, t.name, count(*) AS ile, sum(f.amount) AS suma, min(f.booked_at)::date AS data
FROM fee f LEFT JOIN fee_type t ON t.type_id = f.fee_type
WHERE t.fee_group IS NULL
GROUP BY 1, 2;

\echo '=== 2. Oplaty od sprzedazy bez zamowienia ==='
SELECT f.channel_id, t.fee_group, count(*) AS ile, sum(f.amount) AS suma,
       min(f.booked_at)::date AS od, max(f.booked_at)::date AS do,
       count(*) FILTER (WHERE f.raw_payload -> 'order' ->> 'id' IS NULL) AS bez_numeru_zamowienia,
       count(co.order_id) AS zamowienie_jest_w_bazie
FROM fee f
JOIN fee_type t ON t.type_id = f.fee_type
LEFT JOIN customer_order co ON co.channel_id = f.channel_id
                           AND co.external_id = f.raw_payload -> 'order' ->> 'id'
WHERE t.fee_group IN ('commission', 'shipping') AND f.order_id IS NULL
GROUP BY 1, 2 ORDER BY 1, 2;

\echo '=== 3. Gdzie w zamowieniach sa adresy e-mail (tylko domena, bez nazwy) ==='
WITH RECURSIVE t(channel_id, path, val) AS (
    SELECT channel_id, '', raw_payload FROM customer_order
    UNION ALL
    SELECT t.channel_id, t.path || x.k, x.v
    FROM t CROSS JOIN LATERAL (
        SELECT '.' || key, value FROM jsonb_each(
            CASE WHEN jsonb_typeof(t.val) = 'object' THEN t.val ELSE '{}'::jsonb END)
        UNION ALL
        SELECT '[]', value FROM jsonb_array_elements(
            CASE WHEN jsonb_typeof(t.val) = 'array' THEN t.val ELSE '[]'::jsonb END)
    ) AS x(k, v)
)
SELECT channel_id AS kanal, path AS pole, count(*) AS ile,
       min(regexp_replace(val #>> '{}', '^.*@', '***@')) AS przyklad_domeny
FROM t
WHERE jsonb_typeof(val) = 'string'
  AND val #>> '{}' ~* '[a-z0-9._+-]+@[a-z0-9.-]+[.][a-z]{2,}'
GROUP BY 1, 2 ORDER BY 1, 2;
