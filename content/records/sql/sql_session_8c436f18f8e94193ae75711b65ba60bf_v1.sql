SELECT
  YEAR(order_date) AS order_year,
  SUM(
    CASE
      WHEN order_date < '2026-01-01' THEN total_price
      ELSE unit_price * sale_qty
    END
  ) AS gmv
FROM shopping_us.sale_orders
WHERE order_date >= '2024-01-01'
  AND order_date < '2027-01-01'
GROUP BY YEAR(order_date)
ORDER BY order_year;