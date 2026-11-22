-- 近十年按年 GMV 汇总（2016-2026，每年一行）
-- GMV 口径分界：
--   订单日期 <  2026-01-01：取订单总价 total_price
--   订单日期 >= 2026-01-01：取单价 × 订单数量 unit_price * sale_qty
SELECT
    YEAR(so.order_date) AS sale_year,
    SUM(
        CASE
            WHEN so.order_date < '2026-01-01' THEN so.total_price
            ELSE so.unit_price * so.sale_qty
        END
    ) AS gmv
FROM shopping_us.sale_orders so
WHERE so.status = 1
  AND so.order_date >= '2016-01-01'
  AND so.order_date <  '2027-01-01'
GROUP BY YEAR(so.order_date)
ORDER BY sale_year ASC;