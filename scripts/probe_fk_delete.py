"""A3 前置（二）：外键删除参考行为专项探测。

上一轮发现"删除被引用行没有报错"，需要区分三种可能：
  a) 删除被阻止但异常被吞（不可能，我们捕获了异常）
  b) 删除级联（CASCADE 行为被当成默认）
  c) 删除成功并留下孤儿行（外键只在校验插入时生效）
本脚本对 RESTRICT / CASCADE / SET NULL 三种声明分别建表验证，并检查孤儿行。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pymysql
import pylibseekdb as seekdb

DATA_DIR = Path.home() / "seekdb-labs" / "app-data" / "fk_probe.db"
DB = "probe_fk"


def show(cur, label: str, sql: str) -> None:
    try:
        cur.execute(sql)
        rows = cur.fetchall() if cur.description else []
        print("%-46s -> %s" % (label, rows))
    except Exception as exc:  # noqa: BLE001
        print("%-46s -> EXC %s: %s" % (label, type(exc).__name__, str(exc)[:90]))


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

    for name, action in (("restrict", "RESTRICT"), ("cascade", "CASCADE"), ("setnull", "SET NULL")):
        parent = "p_%s" % name
        child = "c_%s" % name
        cur.execute("DROP TABLE IF EXISTS %s" % child)
        cur.execute("DROP TABLE IF EXISTS %s" % parent)
        cur.execute("CREATE TABLE %s (id INT PRIMARY KEY, name VARCHAR(20)) ORGANIZATION = HEAP" % parent)
        cur.execute(
            """
            CREATE TABLE %s (
                id INT PRIMARY KEY,
                pid INT NULL,
                CONSTRAINT fk_%s FOREIGN KEY (pid) REFERENCES %s (id) ON DELETE %s
            ) ORGANIZATION = HEAP
            """
            % (child, name, parent, action)
        )
        cur.execute("INSERT INTO %s VALUES (1, 'p1')" % parent)
        cur.execute("INSERT INTO %s VALUES (10, 1)" % child)
        print("\n=== %s (ON DELETE %s) ===" % (name, action))
        show(cur, "删除父行", "DELETE FROM %s WHERE id = 1" % parent)
        show(cur, "父表剩余", "SELECT COUNT(*) FROM %s" % parent)
        show(cur, "子表剩余", "SELECT COUNT(*) FROM %s" % child)
        show(cur, "子表 pid 值", "SELECT id, pid FROM %s" % child)

    # 无 ON DELETE 声明时的默认行为
    cur.execute("DROP TABLE IF EXISTS c_default")
    cur.execute("DROP TABLE IF EXISTS p_default")
    cur.execute("CREATE TABLE p_default (id INT PRIMARY KEY) ORGANIZATION = HEAP")
    cur.execute(
        "CREATE TABLE c_default (id INT PRIMARY KEY, pid INT, "
        "CONSTRAINT fk_def FOREIGN KEY (pid) REFERENCES p_default (id)) ORGANIZATION = HEAP"
    )
    cur.execute("INSERT INTO p_default VALUES (1)")
    cur.execute("INSERT INTO c_default VALUES (10, 1)")
    print("\n=== 默认（未声明 ON DELETE） ===")
    show(cur, "删除父行", "DELETE FROM p_default WHERE id = 1")
    show(cur, "子表剩余", "SELECT COUNT(*) FROM c_default")

    # 插入时外键是否仍然生效（用新的父子表验证）
    print("\n=== 插入时外键校验是否仍然生效 ===")
    show(cur, "插入不存在的 pid", "INSERT INTO c_default VALUES (11, 999)")

    conn.close()
    inst.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
