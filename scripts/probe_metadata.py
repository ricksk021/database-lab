"""A7 前置：确认能否从 information_schema 读到列、索引、外键元数据。

如果 information_schema 不可用或不完整，就退回 `SHOW FULL COLUMNS` + `SHOW CREATE TABLE` 解析。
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
        cols = [d[0] for d in cur.description] if cur.description else []
        print("[OK  ] %-46s cols=%s rows=%d" % (label, cols[:6], len(rows)))
        for r in rows[:2]:
            print("        ", r)
        return True
    except Exception as exc:  # noqa: BLE001
        print("[FAIL] %-46s %s: %s" % (label, type(exc).__name__, str(exc)[:80]))
        return False


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            run(cur, "information_schema.columns", (
                "SELECT table_name, column_name, column_type, is_nullable, column_default, "
                "column_key, extra, column_comment FROM information_schema.columns "
                "WHERE table_schema='shop' AND table_name='products' ORDER BY ordinal_position"
            ))
            run(cur, "information_schema.tables", (
                "SELECT table_name, table_type, table_comment FROM information_schema.tables "
                "WHERE table_schema='shop'"
            ))
            run(cur, "information_schema.statistics", (
                "SELECT index_name, non_unique, seq_in_index, column_name, index_type "
                "FROM information_schema.statistics WHERE table_schema='shop' AND table_name='products'"
            ))
            run(cur, "information_schema.key_column_usage", (
                "SELECT constraint_name, column_name, referenced_table_name, referenced_column_name "
                "FROM information_schema.key_column_usage WHERE table_schema='shop' LIMIT 5"
            ))
            run(cur, "SHOW FULL COLUMNS", "SHOW FULL COLUMNS FROM products")

    db.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
