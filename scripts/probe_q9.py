"""修正 Q9（向量排序表达式）与 Q6（选一个流水较多的商品做台账演示）前的验证。"""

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
        print("[OK  ] %-52s rows=%d %s" % (label, len(rows), rows[:2]))
        return rows
    except Exception as exc:  # noqa: BLE001
        print("[FAIL] %-52s %s: %s" % (label, type(exc).__name__, str(exc)[:90]))
        return None


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            print("--- 哪个商品流水最多（Q6 演示样本）---")
            cur.execute(
                "SELECT product_id, COUNT(*) c FROM stock_movements GROUP BY product_id ORDER BY c DESC LIMIT 5"
            )
            print(cur.fetchall())

            print("\n--- Q9 三种写法 ---")
            base = (
                "SELECT p.id, p.name, l2_distance(p.embedding, "
                "(SELECT embedding FROM products WHERE id = 1)) AS distance "
                "FROM products p WHERE p.id <> 1 AND p.status='on_sale' AND p.stock > 0"
            )
            run(cur, "A) 原始距离 + APPROXIMATE", base + " ORDER BY distance APPROXIMATE LIMIT 5")
            run(cur, "B) ROUND 包一层 + APPROXIMATE", (
                "SELECT p.id, p.name, ROUND(l2_distance(p.embedding, "
                "(SELECT embedding FROM products WHERE id = 1)), 4) AS distance "
                "FROM products p WHERE p.id <> 1 AND p.status='on_sale' AND p.stock > 0 "
                "ORDER BY distance APPROXIMATE LIMIT 5"
            ))
            run(cur, "C) 原始距离 + 普通排序", base + " ORDER BY distance LIMIT 5")

            print("\n--- Q9A 的执行计划 ---")
            cur.execute("EXPLAIN " + base + " ORDER BY distance APPROXIMATE LIMIT 5")
            for r in cur.fetchall():
                print("   ", r[0])

    db.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
