"""再探 1210：当查询用到"别的列的索引"，同时带一个 ENUM 列的残余过滤，是否也会失败。

背景：stock_movements 里有 idx_mv_type(movement_type) 与 idx_mv_ref(ref_type, ref_id)，
两者都以 ENUM 列开头/包含 ENUM，需要在 A4 之前确认是否必须移除。
"""

from pathlib import Path
import shutil

import pymysql
import pylibseekdb as seekdb

DB = "probe_enum2"
DATA_DIR = Path.home() / "seekdb-labs" / "app-data" / "enum_probe2.db"


def run(cur, label, sql):
    try:
        cur.execute(sql)
        print("[OK  ] %-56s -> %s" % (label, cur.fetchall()[:1]))
    except Exception as exc:  # noqa: BLE001
        print("[FAIL] %-56s -> %s: %s" % (label, type(exc).__name__, str(exc)[:60]))


def main() -> int:
    if DATA_DIR.exists():
        shutil.rmtree(DATA_DIR)
    DATA_DIR.parent.mkdir(parents=True, exist_ok=True)
    inst = seekdb.open(db_dir=str(DATA_DIR))
    opts = inst.connection_options()
    boot = pymysql.connect(**opts, autocommit=True, charset="utf8mb4")
    with boot.cursor() as c:
        c.execute("CREATE DATABASE IF NOT EXISTS %s" % DB)
    boot.close()
    conn = pymysql.connect(**opts, database=DB, autocommit=True, charset="utf8mb4")
    cur = conn.cursor()

    # A: 只有 ref_id 索引，ENUM 列无索引
    cur.execute(
        "CREATE TABLE t_a (id INT PRIMARY KEY, ref_id INT NOT NULL, ref_type ENUM('s','m') NOT NULL, "
        "KEY k_ref (ref_id)) ORGANIZATION = HEAP"
    )
    cur.execute("INSERT INTO t_a VALUES (1,10,'s'),(2,10,'m'),(3,11,'s')")
    run(cur, "A: ref_id=10 且 ref_type='s'（ENUM 无索引）", "SELECT COUNT(*) FROM t_a WHERE ref_id=10 AND ref_type='s'")
    run(cur, "A: 只用 ref_id", "SELECT COUNT(*) FROM t_a WHERE ref_id=10")
    run(cur, "A: 只用 ref_type", "SELECT COUNT(*) FROM t_a WHERE ref_type='s'")

    # B: 复合索引以 ENUM 列开头
    cur.execute(
        "CREATE TABLE t_b (id INT PRIMARY KEY, ref_id INT NOT NULL, ref_type ENUM('s','m') NOT NULL, "
        "KEY k_ref_type (ref_type, ref_id)) ORGANIZATION = HEAP"
    )
    cur.execute("INSERT INTO t_b VALUES (1,10,'s'),(2,10,'m'),(3,11,'s')")
    run(cur, "B: ref_type='s' AND ref_id=10（复合索引首列 ENUM）", "SELECT COUNT(*) FROM t_b WHERE ref_type='s' AND ref_id=10")
    run(cur, "B: 只 ref_type", "SELECT COUNT(*) FROM t_b WHERE ref_type='s'")
    run(cur, "B: ref_type <> 's'", "SELECT COUNT(*) FROM t_b WHERE ref_type <> 's'")

    # C: 复合索引以 INT 开头、ENUM 在后
    cur.execute(
        "CREATE TABLE t_c (id INT PRIMARY KEY, ref_id INT NOT NULL, ref_type ENUM('s','m') NOT NULL, "
        "KEY k_ref_type (ref_id, ref_type)) ORGANIZATION = HEAP"
    )
    cur.execute("INSERT INTO t_c VALUES (1,10,'s'),(2,10,'m'),(3,11,'s')")
    run(cur, "C: ref_id=10 AND ref_type='s'（索引 INT 在前）", "SELECT COUNT(*) FROM t_c WHERE ref_id=10 AND ref_type='s'")
    run(cur, "C: ref_type='s'（不走索引）", "SELECT COUNT(*) FROM t_c WHERE ref_type='s'")

    # D: 单纯 ENUM 列索引（对照，已知会挂）
    cur.execute("CREATE TABLE t_d (id INT PRIMARY KEY, m ENUM('a','b') NOT NULL, KEY k_m (m)) ORGANIZATION = HEAP")
    cur.execute("INSERT INTO t_d VALUES (1,'a'),(2,'b')")
    run(cur, "D: ENUM 单列索引 + 等值（预期 FAIL）", "SELECT COUNT(*) FROM t_d WHERE m='a'")

    # E: 生产库 stock_movements 现状实测
    print("\n=== 生产库 shop.stock_movements 现状 ===")
    cur.execute("SHOW INDEX FROM shop.stock_movements")
    names = sorted({r[2] for r in cur.fetchall()})
    print("现有索引:", names)
    cur.execute("USE shop")
    run(cur, "WHERE movement_type='purchase_in'", "SELECT COUNT(*) FROM stock_movements WHERE movement_type='purchase_in'")
    run(cur, "WHERE ref_type='stock_in'", "SELECT COUNT(*) FROM stock_movements WHERE ref_type='stock_in'")
    run(cur, "WHERE ref_type='stock_in' AND ref_id=1", "SELECT COUNT(*) FROM stock_movements WHERE ref_type='stock_in' AND ref_id=1")
    run(cur, "WHERE product_id=1 ORDER BY created_at", "SELECT COUNT(*) FROM stock_movements WHERE product_id=1")

    conn.close()
    inst.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
