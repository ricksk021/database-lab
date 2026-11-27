"""打印全部表的索引清单（供 A4 文档的"索引清单"节引用，确保文档与库内实际一致）。"""

from pathlib import Path
import sys

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

from app import db  # noqa: E402
from app.config import settings  # noqa: E402

TABLES = [
    "roles", "users", "categories", "suppliers", "products", "product_suppliers",
    "stock_out_orders", "stock_out_items", "stock_in_orders", "stock_in_items", "stock_movements",
]


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            for t in TABLES:
                cur.execute("SHOW INDEX FROM %s" % t)
                rows = cur.fetchall()
                grouped: dict[str, list[tuple]] = {}
                for r in rows:
                    grouped.setdefault(r[2], []).append(r)
                print("### %s" % t)
                for name, items in grouped.items():
                    cols = ",".join(i[4] for i in items)
                    itype = items[0][10]
                    unique = "UNIQUE" if items[0][1] == 0 else ""
                    print("  %-28s %-30s %-8s %s" % (name, cols, itype, unique))
    db.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
