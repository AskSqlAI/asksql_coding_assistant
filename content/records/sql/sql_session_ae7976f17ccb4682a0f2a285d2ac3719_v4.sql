WITH order_agg AS (
  SELECT
    city,
    YEAR(order_date) AS year,
    SUM(CASE
          WHEN order_date < '2026-01-01' THEN total_price
          ELSE unit_price * sale_qty
        END) AS gmv,
    COUNT(DISTINCT client_id) AS client_count
  FROM shopping_us.sale_orders
  WHERE order_date >= '2024-01-01'
    AND order_date < '2026-01-01'
  GROUP BY city, YEAR(order_date)
),
with_prev AS (
  SELECT
    a.city,
    a.year,
    a.gmv,
    a.client_count,
    p.gmv AS prev_gmv,
    p.client_count AS prev_client_count
  FROM order_agg a
  LEFT JOIN order_agg p
    ON a.city = p.city
   AND a.year = p.year + 1
)
SELECT
  city,
  year,
  gmv AS total_gmv,
  client_count,
  CASE
    WHEN prev_gmv IS NULL OR prev_gmv = 0 THEN NULL
    ELSE (gmv - prev_gmv) / prev_gmv
  END AS gmv_yoy_rate,
  CASE
    WHEN prev_client_count IS NULL OR prev_client_count = 0 THEN NULL
    ELSE (client_count - prev_client_count) / prev_client_count
  END AS client_yoy_rate
FROM with_prev
ORDER BY city, year;