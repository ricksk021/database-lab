"""B3 前置：探测关键查询要用到的 SQL 能力，并确认当前库的数据仍在。

逐项验证：窗口函数、日期函数、CASE/IFNULL、派生表、EXISTS、UNION、GROUP_CONCAT、
以及"累计结存"这类台账常用写法是否可用。
"""

from pathlib import Path
import sys

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

from app import db  # noqa: E402
from app.config import settings  # noqa: E402


def run(cur, label, sql):
    try:
        cur.execute(sql)
        rows = cur.fetchall() if cur.description else []
        head = rows[:2]
        print("[OK  ] %-46s -> %s%s" % (label, head, " ..." if len(rows) > 2 else ""))
        return True
    except Exception as exc:  # noqa: BLE001
        print("[FAIL] %-46s -> %s: %s" % (label, type(exc).__name__, str(exc)[:80]))
        return False


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM products")
            print("products:", cur.fetchone()[0])
            cur.execute("SELECT COUNT(*) FROM stock_movements")
            print("movements:", cur.fetchone()[0])

            print("\n--- 日期/聚合函数 ---")
            run(cur, "DATE_SUB", "SELECT DATE_SUB(NOW(), INTERVAL 30 DAY)")
            run(cur, "DATE_FORMAT", "SELECT DATE_FORMAT(created_at,'%%Y-%%m') d, COUNT(*) FROM stock_out_orders GROUP BY d")
            run(cur, "CASE / IFNULL", "SELECT CASE WHEN stock=0 THEN '缺货' ELSE '有货' END, IFNULL(NULL,0) FROM products LIMIT 1")
            run(cur, "ROUND", "SELECT ROUND(SUM(stock*price),2) FROM products")
            run(cur, "COALESCE+SUM", "SELECT COALESCE(SUM(qty_delta),0) FROM stock_movements WHERE product_id=1")

            print("\n--- 连接/子查询 ---")
            run(cur, "三表 JOIN", "SELECT p.name, c.name, s.name FROM products p JOIN categories c ON c.id=p.category_id "
                                 "JOIN product_suppliers ps ON ps.product_id=p.id AND ps.is_primary=1 "
                                 "JOIN suppliers s ON s.id=ps.supplier_id LIMIT 2")
            run(cur, "派生表", "SELECT t.cat, t.cnt FROM (SELECT category_id AS cat, COUNT(*) AS cnt FROM products GROUP BY category_id) t LIMIT 2")
            run(cur, "EXISTS", "SELECT name FROM products p WHERE EXISTS (SELECT 1 FROM stock_out_items i WHERE i.product_id=p.id) LIMIT 2")
            run(cur, "UNION ALL", "SELECT 1 AS x UNION ALL SELECT 2")
            run(cur, "LEFT JOIN + IS NULL", "SELECT p.id FROM products p LEFT JOIN stock_movements m ON m.product_id=p.id WHERE m.id IS NULL LIMIT 2")
            run(cur, "IN 子查询", "SELECT name FROM products WHERE id IN (SELECT product_id FROM stock_out_items) LIMIT 2")

            print("\n--- 窗口函数（台账累计结存要用）---")
            run(cur, "SUM() OVER (ORDER BY)", "SELECT id, qty_delta, SUM(qty_delta) OVER (ORDER BY id) AS running FROM stock_movements WHERE product_id=1")
            run(cur, "ROW_NUMBER() OVER", "SELECT id, ROW_NUMBER() OVER (ORDER BY id) rn FROM stock_movements WHERE product_id=1 LIMIT 3")
            run(cur, "RANK() OVER (PARTITION)", "SELECT product_id, SUM(qty_delta) s, RANK() OVER (ORDER BY SUM(qty_delta) DESC) r FROM stock_movements GROUP BY product_id LIMIT 3")

            print("\n--- 其它 ---")
            run(cur, "GROUP_CONCAT", "SELECT GROUP_CONCAT(name) FROM categories")
            run(cur, "LIMIT 参数占位（PyMySQL 渲染）", "SELECT id FROM products LIMIT 3")
            run(cur, "ORDER BY 距离表达式", "SELECT l2_distance(embedding, (SELECT embedding FROM products WHERE id=1)) d FROM products ORDER BY d LIMIT 2")
            run(cur, "MATCH AGAINST 布尔模式", "SELECT id FROM products WHERE MATCH(name,description) AGAINST('+台灯' IN BOOLEAN MODE) LIMIT 3")
            run(cur, "MATCH 结果 ordering", "SELECT id, MATCH(name,description) AGAINST('台灯') s FROM products WHERE MATCH(name,description) AGAINST('台灯') ORDER BY s DESC LIMIT 3")

    db.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
