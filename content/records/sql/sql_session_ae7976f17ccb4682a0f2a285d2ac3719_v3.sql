SELECT
  city,
  COUNT(DISTINCT client_id) AS client_count
FROM shopping_us.sale_orders
GROUP BY city
ORDER BY client_count DESC
LIMIT 5;