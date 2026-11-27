-- =============================================================================
-- 数据库应用大实验 · 关键业务查询集
-- 文件：sql/03_queries.sql
-- 用途：① 报告"关键业务查询"交付物；② 应用页面的 SQL 来源；③ 测试与演示。
--
-- 文件格式约定（scripts/run_queries.py 按此解析）：
--   `-- @q <编号> <说明>` 开启一条查询，到下一条 @q 或文件末尾结束。
--
-- 覆盖实验要求中的：
--   - 至少一项多表 JOIN（Q1、Q7）
--   - 至少一项聚合统计（Q2、Q3、Q4）
--   - 综合条件查询（Q5、Q8）
--   - 库存台账与对账（Q6、Q11）
--   - 语义检索与关键词检索（Q9、Q10）
--   - 权限相关的数据视图（Q12）
-- =============================================================================

-- @q Q1 商品列表：商品 + 分类 + 主供应商（三表 JOIN）
-- 说明：前台商品列表与后台商品管理的共用查询；只取主供应商，避免一个商品出现多行。
SELECT p.id,
       p.sku,
       p.name,
       c.name                        AS category,
       s.name                        AS primary_supplier,
       p.price,
       p.stock,
       p.safety_stock,
       CASE WHEN p.stock = 0 THEN '缺货'
            WHEN p.stock <= p.safety_stock THEN '低于安全库存'
            ELSE '正常' END          AS stock_status,
       p.status
FROM products p
JOIN categories c ON c.id = p.category_id
LEFT JOIN product_suppliers ps ON ps.product_id = p.id AND ps.is_primary = 1
LEFT JOIN suppliers s ON s.id = ps.supplier_id
ORDER BY p.id
LIMIT 12;

-- @q Q2 分类维度聚合：商品数、库存件数、库存金额、缺货数
-- 说明：统计报表的基础口径（见 docs/数据库设计.md §1.6），金额按售价计。
SELECT c.name                                  AS category,
       COUNT(p.id)                             AS product_count,
       COALESCE(SUM(p.stock), 0)                AS stock_qty,
       ROUND(COALESCE(SUM(p.stock * p.price), 0), 2) AS stock_amount,
       SUM(CASE WHEN p.stock = 0 THEN 1 ELSE 0 END)  AS out_of_stock,
       SUM(CASE WHEN p.stock > 0 AND p.stock <= p.safety_stock THEN 1 ELSE 0 END) AS low_stock
FROM categories c
LEFT JOIN products p ON p.category_id = c.id
GROUP BY c.id, c.name
ORDER BY stock_amount DESC;

-- @q Q3 近 30 天出入库汇总：按流水类型聚合
-- 说明：期间入库量/出库量口径（§1.6）。出库取负号还原为正数便于阅读。
SELECT movement_type,
       COUNT(*)                       AS movement_count,
       SUM(CASE WHEN qty_delta > 0 THEN qty_delta ELSE 0 END)  AS in_qty,
       SUM(CASE WHEN qty_delta < 0 THEN -qty_delta ELSE 0 END) AS out_qty,
       SUM(qty_delta)                 AS net_qty
FROM stock_movements
WHERE created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
GROUP BY movement_type
ORDER BY movement_count DESC;

-- @q Q4 出库 Top10 商品（按出库数量，聚合 + Top-N）
SELECT p.id,
       p.name,
       c.name                     AS category,
       SUM(-m.qty_delta)          AS sold_qty,
       ROUND(SUM(-m.qty_delta * p.price), 2) AS sold_amount
FROM stock_movements m
JOIN products p ON p.id = m.product_id
JOIN categories c ON c.id = p.category_id
WHERE m.movement_type IN ('sale_out', 'issue_out')
GROUP BY p.id, p.name, c.name
ORDER BY sold_qty DESC
LIMIT 10;

-- @q Q5 低库存预警：含主供应商与供货周期（便于直接下单补货）
-- 说明：Q5 的"预警"口径是 stock <= safety_stock 且仍在上架状态。
SELECT p.id,
       p.sku,
       p.name,
       c.name            AS category,
       p.stock,
       p.safety_stock,
       (p.safety_stock - p.stock) AS shortage,
       s.name            AS supplier,
       s.contact_name,
       s.phone,
       ps.lead_time_days
FROM products p
JOIN categories c ON c.id = p.category_id
LEFT JOIN product_suppliers ps ON ps.product_id = p.id AND ps.is_primary = 1
LEFT JOIN suppliers s ON s.id = ps.supplier_id
WHERE p.status = 'on_sale'
  AND p.stock <= p.safety_stock
ORDER BY (p.safety_stock - p.stock) DESC, p.id
LIMIT 10;

-- @q Q6 库存台账：某商品的流水与累计结存（窗口函数）
-- 说明：running_total 由流水累加得出，应当与 qty_after 完全一致；
--       这也是 D5 台账页面的核心 SQL（应用里把 product_id 作为参数传入）。
--       这里自动取"流水条数最多的商品"，保证示例有足够多行可看。
SELECT id,
       movement_type,
       qty_delta,
       qty_after,
       SUM(qty_delta) OVER (ORDER BY created_at, id) AS running_total,
       ref_type,
       ref_id,
       created_at
FROM stock_movements
WHERE product_id = (
        SELECT product_id FROM stock_movements
        GROUP BY product_id ORDER BY COUNT(*) DESC, product_id LIMIT 1
      )
ORDER BY created_at, id;

-- @q Q7 入库单明细：单据 + 供应商 + 商品 + 制单人（四表 JOIN）
SELECT o.order_no,
       o.order_type,
       o.status,
       s.name        AS supplier,
       u.username    AS created_by,
       p.sku,
       p.name        AS product,
       i.qty,
       i.unit_price,
       i.amount,
       o.total_amount,
       o.created_at
FROM stock_in_orders o
JOIN stock_in_items i ON i.order_id = o.id
JOIN products p ON p.id = i.product_id
LEFT JOIN suppliers s ON s.id = o.supplier_id
JOIN users u ON u.id = o.created_by
ORDER BY o.created_at DESC, o.id, i.id
LIMIT 12;

-- @q Q8 退货冲销核对：每张退货单的退货量与原出库单出库量对比
-- 说明：用于验证"退货不得超过已出库量"。allowed 为原单出库量，returned 为已退量。
SELECT ret.order_no                       AS return_order,
       src.order_no                       AS source_out_order,
       p.name                             AS product,
       SUM(src_i.qty)                     AS out_qty,
       SUM(ret_i.qty)                     AS return_qty,
       SUM(src_i.qty) - SUM(ret_i.qty)    AS remaining
FROM stock_in_orders ret
JOIN stock_out_orders src ON src.id = ret.source_out_order_id
JOIN stock_in_items ret_i ON ret_i.order_id = ret.id
JOIN stock_out_items src_i ON src_i.order_id = src.id AND src_i.product_id = ret_i.product_id
JOIN products p ON p.id = ret_i.product_id
WHERE ret.order_type = 'return_in'
GROUP BY ret.order_no, src.order_no, p.name
ORDER BY ret.order_no;

-- @q Q9 相似商品推荐：以某商品的向量做 Top-5 近邻（item-item 语义检索）
-- 说明：本查询用子查询取商品 1 的向量，因此**不能**加 APPROXIMATE
--       （引擎限制：APPROXIMATE 的查询向量必须是字面量或列引用，见 docs/数据库设计.md §3.4）。
--       应用里的写法是把 BGE 生成的 512 维向量作为参数传入，并使用近似检索：
--         SELECT ... , l2_distance(p.embedding, %s) AS distance
--         FROM products p WHERE ... ORDER BY distance APPROXIMATE LIMIT 5
--       执行计划为 VECTOR INDEX SCAN（证据：docs/报告素材/A4-index/explain-evidence.md）。
SELECT p.id,
       p.name,
       c.name AS category,
       p.price,
       p.stock,
       ROUND(l2_distance(p.embedding, (SELECT embedding FROM products WHERE id = 1)), 4) AS distance
FROM products p
JOIN categories c ON c.id = p.category_id
WHERE p.id <> 1
  AND p.status = 'on_sale'
  AND p.stock > 0
ORDER BY distance
LIMIT 5;

-- @q Q10 关键词检索：ik 分词全文检索，按相关度排序
-- 说明：与 Q9 的语义检索互补——关键词精确命中（"台灯"）时全文索引更快更准。
SELECT id,
       name,
       ROUND(MATCH(name, description) AGAINST('台灯'), 4) AS score
FROM products
WHERE MATCH(name, description) AGAINST('台灯')
ORDER BY score DESC
LIMIT 5;

-- @q Q11 库存恒等式对账：Σ(qty_delta) 必须等于 products.stock
-- 说明：正常情况下应返回 0 行；D5 台账页与 G1 自动化测试都会调用。
SELECT p.id, p.sku, p.stock, COALESCE(SUM(m.qty_delta), 0) AS movement_sum
FROM products p
LEFT JOIN stock_movements m ON m.product_id = p.id
GROUP BY p.id, p.sku, p.stock
HAVING p.stock <> COALESCE(SUM(m.qty_delta), 0);

-- @q Q12 用户与角色（权限视图）：谁能做什么
SELECT u.id,
       u.username,
       u.full_name,
       r.code                                   AS role_code,
       r.name                                   AS role_name,
       CASE WHEN u.is_active = 1 THEN '启用' ELSE '停用' END AS status,
       u.last_login_at
FROM users u
JOIN roles r ON r.id = u.role_id
ORDER BY u.id;
