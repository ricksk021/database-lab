"""A3 前置：探测 seekdb 1.4.0.post1 对建表语法的支持情况。

目的：避免把 MySQL 语法直接搬到 seekdb 上导致 DDL 失败或"看起来建成功、约束其实没生效"。
每一项都记录 成功/失败 与错误信息，结果用于确定 sql/01_schema.sql 的写法。
"""

from __future__ import annotations

import shutil
import sys
import traceback
from pathlib import Path

import pymysql
import pylibseekdb as seekdb

DATA_DIR = Path.home() / "seekdb-labs" / "app-data" / "schema_probe.db"
DB = "probe_schema"
results: list[tuple[str, str, str]] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, "OK" if ok else "FAIL", detail))
    print("[%s] %s %s" % ("OK" if ok else "FAIL", name, detail))


def try_sql(cur, name: str, sql: str) -> bool:
    try:
        cur.execute(sql)
        record(name, True)
        return True
    except Exception as exc:  # noqa: BLE001
        record(name, False, repr(exc)[:200])
        return False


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

    # 1) 基础类型 + 注释 + 默认值
    try_sql(
        cur,
        "COMMENT / TINYINT(1) / VARCHAR DEFAULT '' / DATETIME DEFAULT CURRENT_TIMESTAMP",
        """
        CREATE TABLE t_base (
            id TINYINT(1) NOT NULL DEFAULT 1 COMMENT '主键测试',
            code VARCHAR(16) NOT NULL DEFAULT '' COMMENT '编码',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
            PRIMARY KEY (id)
        ) ORGANIZATION = HEAP
        """,
    )

    # 2) ENUM
    enum_ok = try_sql(
        cur,
        "ENUM 列",
        """
        CREATE TABLE t_enum (
            id INT PRIMARY KEY,
            status ENUM('on_sale','off_sale') NOT NULL DEFAULT 'on_sale'
        ) ORGANIZATION = HEAP
        """,
    )
    if enum_ok:
        try:
            cur.execute("INSERT INTO t_enum (id, status) VALUES (1, 'bad_value')")
            record("ENUM 拒绝非法值", False, "插入了非法值但没有报错")
        except Exception as exc:  # noqa: BLE001
            record("ENUM 拒绝非法值", True, type(exc).__name__)

    # 3) ON UPDATE CURRENT_TIMESTAMP
    try_sql(
        cur,
        "DATETIME ON UPDATE CURRENT_TIMESTAMP",
        """
        CREATE TABLE t_onupdate (
            id INT PRIMARY KEY,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        ) ORGANIZATION = HEAP
        """,
    )

    # 4) CHECK 约束（含 IN / 范围）
    check_ok = try_sql(
        cur,
        "CHECK 约束（>= / IN）",
        """
        CREATE TABLE t_check (
            id INT PRIMARY KEY,
            price DECIMAL(10,2) NOT NULL,
            status VARCHAR(16) NOT NULL,
            CONSTRAINT ck_price CHECK (price >= 0),
            CONSTRAINT ck_status CHECK (status IN ('on_sale','off_sale'))
        ) ORGANIZATION = HEAP
        """,
    )
    if check_ok:
        for label, sql in (
            ("CHECK 负数价格", "INSERT INTO t_check VALUES (1, -1, 'on_sale')"),
            ("CHECK 非法状态", "INSERT INTO t_check VALUES (2, 1, 'x')"),
        ):
            try:
                cur.execute(sql)
                record(label, False, "未拦截")
            except Exception as exc:  # noqa: BLE001
                record(label, True, "%s: %s" % (type(exc).__name__, str(exc)[:60]))

    # 5) 外键：两个外键指向同一张表 + RESTRICT + 复合唯一
    try_sql(
        cur,
        "建表：FK×2 指向同表 / ON DELETE RESTRICT / 复合 UNIQUE",
        """
        CREATE TABLE t_user (
            id INT PRIMARY KEY,
            name VARCHAR(20) NOT NULL UNIQUE
        ) ORGANIZATION = HEAP
        """,
    )
    fk_ok = try_sql(
        cur,
        "FK 约束（两次引用同一表）",
        """
        CREATE TABLE t_order (
            id INT PRIMARY KEY,
            creator_id INT NOT NULL,
            confirmer_id INT NULL,
            product_id INT NOT NULL,
            qty INT NOT NULL,
            CONSTRAINT fk_o_creator FOREIGN KEY (creator_id) REFERENCES t_user (id) ON DELETE RESTRICT,
            CONSTRAINT fk_o_confirmer FOREIGN KEY (confirmer_id) REFERENCES t_user (id) ON DELETE SET NULL,
            CONSTRAINT uq_order_product UNIQUE (id, product_id),
            CONSTRAINT ck_qty CHECK (qty > 0)
        ) ORGANIZATION = HEAP
        """,
    )
    if fk_ok:
        cur.execute("INSERT INTO t_user VALUES (1, 'alice')")
        try:
            cur.execute("INSERT INTO t_order VALUES (1, 999, NULL, 1, 1)")
            record("FK 拒绝不存在的引用", False, "插入了孤儿外键但没有报错")
        except Exception as exc:  # noqa: BLE001
            record("FK 拒绝不存在的引用", True, type(exc).__name__)
        try:
            cur.execute("DELETE FROM t_user WHERE id = 1")
            record("ON DELETE RESTRICT 生效", False, "删除被引用行没有报错")
        except Exception as exc:  # noqa: BLE001
            record("ON DELETE RESTRICT 生效", True, type(exc).__name__)

    # 6) 复合主键 + AUTO_INCREMENT
    try_sql(
        cur,
        "AUTO_INCREMENT 主键",
        """
        CREATE TABLE t_auto (
            id INT PRIMARY KEY AUTO_INCREMENT,
            name VARCHAR(20) NOT NULL
        ) ORGANIZATION = HEAP
        """,
    )
    try:
        cur.execute("INSERT INTO t_auto (name) VALUES ('a'), ('b')")
        cur.execute("SELECT id FROM t_auto ORDER BY id")
        record("AUTO_INCREMENT 连续自增", True, str(cur.fetchall()))
    except Exception as exc:  # noqa: BLE001
        record("AUTO_INCREMENT 连续自增", False, repr(exc)[:120])

    # 7) 复合主键
    try_sql(
        cur,
        "复合主键",
        """
        CREATE TABLE t_composite (
            order_id INT NOT NULL,
            line_no INT NOT NULL,
            PRIMARY KEY (order_id, line_no)
        ) ORGANIZATION = HEAP
        """,
    )

    # 8) VECTOR 列 NOT NULL + FULLTEXT(ik) 多列 + 普通索引
    try_sql(
        cur,
        "VECTOR(512) NOT NULL + FULLTEXT(name,description) ik + 普通索引",
        """
        CREATE TABLE t_vec (
            id INT PRIMARY KEY AUTO_INCREMENT,
            name VARCHAR(120) NOT NULL,
            description TEXT NOT NULL,
            category_id INT NOT NULL,
            embedding VECTOR(512) NOT NULL,
            VECTOR INDEX idx_vec (embedding) WITH (DISTANCE=l2, TYPE=hnsw, LIB=vsag, SYNC_MODE=ASYNC),
            FULLTEXT INDEX idx_ft (name, description) WITH PARSER ik,
            KEY idx_cat (category_id)
        ) ORGANIZATION = HEAP
        """,
    )

    # 9) 视图
    try_sql(cur, "CREATE VIEW", "CREATE VIEW v_t AS SELECT id, name FROM t_user")

    # 10) TEXT 列建普通索引（预期失败，验证边界）
    try_sql(
        cur,
        "TEXT 列上建普通索引（预期不支持/需前缀）",
        "CREATE TABLE t_textidx (id INT PRIMARY KEY, d TEXT, KEY k_d (d)) ORGANIZATION = HEAP",
    )

    # 11) 前缀索引
    try_sql(
        cur,
        "VARCHAR 前缀索引 KEY k(name(10))",
        "CREATE TABLE t_prefix (id INT PRIMARY KEY, n VARCHAR(100), KEY k_n (n(10))) ORGANIZATION = HEAP",
    )

    print("\n==== 汇总 ====")
    ok = sum(1 for _, s, _ in results if s == "OK")
    print("通过 %d / %d" % (ok, len(results)))
    for name, st, detail in results:
        if st == "FAIL":
            print("  FAIL:", name, "|", detail)

    conn.close()
    inst.close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
