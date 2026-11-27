"""A4 前置：探测 seekdb 对 EXPLAIN / 索引提示 / 执行计划字段的支持。

A4 要做"索引前后对比"，必须先确认：
  1) EXPLAIN 是否可用、返回哪些列（能否看出走了哪个索引）
  2) 是否支持 IGNORE INDEX / FORCE INDEX（用于同一 SQL 的对照实验）
  3) 聚合、JOIN、向量检索、全文检索的执行计划能否被 EXPLAIN
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pymysql
import pylibseekdb as seekdb

DATA_DIR = Path.home() / "seekdb-labs" / "app-data" / "explain_probe.db"
DB = "probe_explain"


def run(cur, label: str, sql: str, fetch: bool = True) -> None:
    try:
        cur.execute(sql)
        rows = cur.fetchall() if (fetch and cur.description) else []
        print("\n=== %s ===" % label)
        print("SQL:", sql.strip().replace("\n", " ")[:120])
        if cur.description:
            print("cols:", [d[0] for d in cur.description])
        for r in rows[:8]:
            print("  ", r)
    except Exception as exc:  # noqa: BLE001
        print("\n=== %s ===" % label)
        print("  EXC %s: %s" % (type(exc).__name__, str(exc)[:160]))


def main() -> int:
    if DATA_DIR.exists():
        shutil.rmtree(DATA_DIR)
    DATA_DIR.parent.mkdir(parents=True, exist_ok=True)
    inst = seekdb.open(db_dir=str(DATA_DIR))
    opts = inst.connection_options()
    boot = pymysql.connect(**opts, autocommit=True, charset="utf8mb4")
    with boot.cursor() as cur:
        cur.execute("CREATE DATABASE IF NOT EXISTS %s" % DB)
    boot.close()

    conn = pymysql.connect(**opts, database=DB, autocommit=True, charset="utf8mb4")
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE t_plan (
            id INT PRIMARY KEY AUTO_INCREMENT,
            cat_id INT NOT NULL,
            name VARCHAR(80) NOT NULL,
            stock INT NOT NULL DEFAULT 0,
            price DECIMAL(10,2) NOT NULL,
            embedding VECTOR(8) NOT NULL,
            KEY idx_cat (cat_id),
            KEY idx_stock (stock),
            VECTOR INDEX idx_vec (embedding) WITH (DISTANCE=l2, TYPE=hnsw, LIB=vsag, SYNC_MODE=ASYNC),
            FULLTEXT INDEX idx_ft (name) WITH PARSER ik
        ) ORGANIZATION = HEAP
        """
    )
    vec = "[0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8]"
    rows = [("商品%d" % i, i % 5, i % 20, 10.0 + i, vec) for i in range(1, 61)]
    cur.executemany(
        "INSERT INTO t_plan (name, cat_id, stock, price, embedding) VALUES (%s,%s,%s,%s,%s)", rows
    )
    cur.execute("CALL dbms_index_manager.REFRESH()")

    run(cur, "EXPLAIN 普通过滤（有 idx_cat）", "EXPLAIN SELECT id, name FROM t_plan WHERE cat_id = 3")
    run(cur, "EXPLAIN 范围条件（有 idx_stock）", "EXPLAIN SELECT id FROM t_plan WHERE stock > 10")
    run(cur, "EXPLAIN 聚合", "EXPLAIN SELECT cat_id, COUNT(*), SUM(price) FROM t_plan GROUP BY cat_id")
    run(cur, "EXPLAIN 向量检索", "EXPLAIN SELECT id FROM t_plan ORDER BY l2_distance(embedding, '[1,0,0,0,0,0,0,0]') APPROXIMATE LIMIT 5")
    run(cur, "EXPLAIN 全文检索", "EXPLAIN SELECT id FROM t_plan WHERE MATCH(name) AGAINST('商品1' IN NATURAL LANGUAGE MODE)")
    run(cur, "EXPLAIN FORMAT=JSON", "EXPLAIN FORMAT=JSON SELECT id FROM t_plan WHERE cat_id = 3")
    run(cur, "IGNORE INDEX 是否支持", "SELECT COUNT(*) FROM t_plan IGNORE INDEX (idx_cat) WHERE cat_id = 3")
    run(cur, "FORCE INDEX 是否支持", "SELECT COUNT(*) FROM t_plan FORCE INDEX (idx_cat) WHERE cat_id = 3")
    run(cur, "USE INDEX 是否支持", "SELECT COUNT(*) FROM t_plan USE INDEX (idx_stock) WHERE stock > 10")
    run(cur, "无索引列（name）过滤", "EXPLAIN SELECT id FROM t_plan WHERE name = '商品3'")
    run(cur, "SHOW INDEX FROM t_plan", "SHOW INDEX FROM t_plan")

    conn.close()
    inst.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
