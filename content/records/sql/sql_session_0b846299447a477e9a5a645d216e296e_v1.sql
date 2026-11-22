WITH channel_totals AS (
    SELECT
        so.sale_channel,
        SUM(so.total_price) AS channel_sales,
        COUNT(DISTINCT so.order_id) AS channel_orders,
        SUM(so.sale_qty) AS channel_qty,
        AVG(so.discount_rate) AS channel_avg_discount
    FROM shopping_us.sale_orders so
    WHERE so.status = 0
      AND so.order_date >= '2026-01-01'
      AND so.order_date <  '2027-01-01'
    GROUP BY so.sale_channel
),
product_channel_sales AS (
    SELECT
        so.product_id,
        p.product_name,
        p.category AS product_category,
        so.sale_channel,
        SUM(so.total_price) AS product_sales
    FROM shopping_us.sale_orders so
    JOIN shopping_us.products p
      ON p.product_id = so.product_id
    WHERE so.status = 0
      AND so.order_date >= '2026-01-01'
      AND so.order_date <  '2027-01-01'
    GROUP BY so.product_id, p.product_name, p.category, so.sale_channel
),
best_product AS (
    SELECT *
    FROM product_channel_sales
    ORDER BY product_sales DESC
    LIMIT 1
)
SELECT
    bp.product_name,
    bp.product_category,
    bp.sale_channel,
    bp.product_sales,
    ct.channel_sales,
    ct.channel_orders,
    ct.channel_qty,
    ct.channel_avg_discount,
    ct.channel_sales / NULLIF(total.all_channel_sales, 0) AS channel_sales_share
FROM best_product bp
JOIN channel_totals ct
  ON ct.sale_channel = bp.sale_channel
CROSS JOIN (
    SELECT SUM(channel_sales) AS all_channel_sales
    FROM channel_totals
) total