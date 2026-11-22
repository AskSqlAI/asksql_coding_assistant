SELECT
  SUM(o.unit_price * o.sale_qty) AS monthly_sales_amount
FROM shopping_us.sale_orders AS o
WHERE o.order_date >= '2026-11-01'
  AND o.order_date < '2026-12-01'