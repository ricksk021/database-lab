-- =============================================================================
-- 数据库应用大实验 · 视图定义
-- 文件：sql/04_views.sql
--
-- 为什么用视图（对应报告 6.2 与设计文档 §5）：
--   1) 把"在售 + 有货"这类业务口径固化下来，前台列表、语义检索、统计报表共用同一口径，
--      避免各处 SQL 各写一遍 WHERE，改口径时只改一处；
--   2) 把多表 JOIN（商品/分类/主供应商）封装，页面层只写单表查询；
--   3) 对账类查询（库存恒等式）做成视图，任何角色都能直接查异常，而不用记复杂 SQL。
--
-- 注意：视图里**不选 embedding 列**（512 维向量没有展示价值，`SELECT *` 时反而拖慢页面）；
--       语义检索的 SQL 直接查 products 表并自行 ORDER BY l2_distance(...)，
--       视图负责"在售 + 有货"的口径，两者复用同一组 WHERE 条件。
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. 在售商品视图：前台列表 / 语义检索 / 相似推荐的统一数据源
--    "在售且库存大于 0"= 可售；同时给出库存状态与主供应商，供页面展示。
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_on_sale_products AS
SELECT p.id,
       p.sku,
       p.name,
       p.description,
       p.category_id,
       c.name                                   AS category_name,
       p.price,
       p.stock,
       p.safety_stock,
       p.image_url,
       s.name                                   AS primary_supplier,
       CASE WHEN p.stock <= p.safety_stock THEN '偏低' ELSE '充足' END AS stock_level
FROM products p
JOIN categories c ON c.id = p.category_id
LEFT JOIN product_suppliers ps ON ps.product_id = p.id AND ps.is_primary = 1
LEFT JOIN suppliers s ON s.id = ps.supplier_id
WHERE p.status = 'on_sale'
  AND p.stock > 0;

-- -----------------------------------------------------------------------------
-- 2. 低库存预警视图：库存 <= 安全库存 且在售
--    带上主供应商联系人与供货周期，仓管可以直接照着补货。
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_low_stock AS
SELECT p.id,
       p.sku,
       p.name,
       c.name                          AS category_name,
       p.stock,
       p.safety_stock,
       (p.safety_stock - p.stock)      AS shortage,
       s.name                          AS supplier_name,
       s.contact_name,
       s.phone,
       ps.lead_time_days
FROM products p
JOIN categories c ON c.id = p.category_id
LEFT JOIN product_suppliers ps ON ps.product_id = p.id AND ps.is_primary = 1
LEFT JOIN suppliers s ON s.id = ps.supplier_id
WHERE p.status = 'on_sale'
  AND p.stock <= p.safety_stock;

-- -----------------------------------------------------------------------------
-- 3. 库存对账视图：Σ流水 != 当前库存 的商品（正常情况下该视图为空）
--    台账页与自动化测试都直接查这个视图；为空即"账实相符"。
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_stock_reconciliation AS
SELECT p.id,
       p.sku,
       p.name,
       p.stock                          AS stock_in_products,
       COALESCE(SUM(m.qty_delta), 0)     AS stock_in_movements,
       p.stock - COALESCE(SUM(m.qty_delta), 0) AS diff
FROM products p
LEFT JOIN stock_movements m ON m.product_id = p.id
GROUP BY p.id, p.sku, p.name, p.stock
HAVING p.stock <> COALESCE(SUM(m.qty_delta), 0);
