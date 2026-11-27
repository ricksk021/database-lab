"""检索质量抽样：打印若干真实需求查询的 Top-5 与 L2 距离，用于判断文案是否缺"场景词"。"""

from pathlib import Path
import sys

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.embedding import encode_query  # noqa: E402

QUERIES = [
    "夏天宿舍太热想降温",
    "宿舍晚上敲键盘不想吵到室友",
    "适合宿舍用的便携小台灯",
    "给猫玩的玩具",
    "厨房空间小想省地方的收纳",
    "办公室久坐腰不舒服",
    "出差要带一个不占地方的充电器",
    "擦高层窗户的清洁工具",
]


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            for q in QUERIES:
                vec = db.vector_literal(encode_query(q))
                cur.execute(
                    "SELECT p.name, c.name, p.price, p.stock, l2_distance(p.embedding, %s) AS d "
                    "FROM products p JOIN categories c ON c.id = p.category_id "
                    "WHERE p.status='on_sale' AND p.stock > 0 ORDER BY d APPROXIMATE LIMIT 5",
                    (vec,),
                )
                print("\n查询：%s" % q)
                for i, (name, cat, price, stock, dist) in enumerate(cur.fetchall(), 1):
                    print("  %d. %-18s | %-6s | ¥%-7s 库存%-4s | L2=%.4f" % (i, name, cat, price, stock, dist))
    db.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
