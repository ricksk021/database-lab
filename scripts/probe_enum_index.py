"""隔离 1210 的根因：ENUM 类型 vs 二级索引，到底哪个触发。

四张结构不同的小表，同样的查询，逐一对比：
  t_enum_idx    ENUM + KEY
  t_enum_noidx  ENUM 无 KEY
  t_varchar_idx VARCHAR + KEY
  t_varchar_noidx VARCHAR 无 KEY
"""

from pathlib import Path
import shutil

import pymysql
import pylibseekdb as seekdb

DB = "probe_enum"
DATA_DIR = Path.home() / "seekdb-labs" / "app-data" / "enum_probe.db"


def try_q(cur, label, sql):
    try:
        cur.execute(sql)
        print("[OK  ] %-46s -> %s" % (label, cur.fetchall()[:1]))
    except Exception as exc:  # noqa: BLE001
        print("[FAIL] %-46s -> %s: %s" % (label, type(exc).__name__, str(exc)[:60]))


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

    specs = {
        "t_enum_idx": "s ENUM('on_sale','off_sale') NOT NULL DEFAULT 'on_sale', KEY k_s (s)",
        "t_enum_noidx": "s ENUM('on_sale','off_sale') NOT NULL DEFAULT 'on_sale'",
        "t_varchar_idx": "s VARCHAR(16) NOT NULL DEFAULT 'on_sale', KEY k_s (s)",
        "t_varchar_noidx": "s VARCHAR(16) NOT NULL DEFAULT 'on_sale'",
    }
    for name, coldef in specs.items():
        cur.execute("CREATE TABLE %s (id INT PRIMARY KEY, %s) ORGANIZATION = HEAP" % (name, coldef))
        cur.execute("INSERT INTO %s VALUES (1,'on_sale'),(2,'off_sale'),(3,'on_sale')" % name)

    for name in specs:
        print("\n=== %s ===" % name)
        try_q(cur, "WHERE s = 'on_sale'", "SELECT COUNT(*) FROM %s WHERE s = 'on_sale'" % name)
        try_q(cur, "WHERE s IN ('on_sale')", "SELECT COUNT(*) FROM %s WHERE s IN ('on_sale')" % name)
        try_q(cur, "WHERE s <> 'on_sale'", "SELECT COUNT(*) FROM %s WHERE s <> 'on_sale'" % name)
        try_q(cur, "WHERE s IS NOT NULL", "SELECT COUNT(*) FROM %s WHERE s IS NOT NULL" % name)
        try_q(cur, "ORDER BY s", "SELECT id FROM %s ORDER BY s" % name)
        try_q(cur, "GROUP BY s", "SELECT s, COUNT(*) FROM %s GROUP BY s" % name)

    print("\n=== 生产库 products（ENUM + idx_products_status）===")
    conn.select_db("shop")
    try_q(cur, "WHERE status='on_sale'", "SELECT COUNT(*) FROM products WHERE status='on_sale'")
    try_q(cur, "WHERE status='on_sale' IGNORE INDEX", "SELECT COUNT(*) FROM products IGNORE INDEX (idx_products_status) WHERE status='on_sale'")
    try_q(cur, "ORDER BY status LIMIT 1", "SELECT id FROM products ORDER BY status LIMIT 1")
    try_q(cur, "GROUP BY status", "SELECT status, COUNT(*) FROM products GROUP BY status")

    print("\n=== 直接删掉 status 索引再试（仅本测试库的 products 副本）===")
    cur.execute("CREATE TABLE p_copy (id INT PRIMARY KEY, s ENUM('on_sale','off_sale') NOT NULL, KEY k_s (s)) ORGANIZATION = HEAP")
    cur.execute("INSERT INTO p_copy VALUES (1,'on_sale')")
    try_q(cur, "副本：有索引+过滤", "SELECT COUNT(*) FROM p_copy WHERE s='on_sale'")
    cur.execute("ALTER TABLE p_copy DROP INDEX k_s")
    try_q(cur, "副本：删索引后过滤", "SELECT COUNT(*) FROM p_copy WHERE s='on_sale'")

    conn.close()
    inst.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
