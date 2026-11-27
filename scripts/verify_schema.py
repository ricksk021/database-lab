"""A3 验收脚本：把 sql/01_schema.sql 应用到独立测试库，并逐条验证约束是否真的生效。

为什么单独写脚本而不是直接在应用库里跑：
  1) 应用库里有数据，不能反复 DROP；
  2) 这里的断言会作为"数据库设计已落实"的证据写进报告素材。

用法（WSL，ext4 上）：
    ~/seekdb-labs/app/.venv/bin/python /mnt/f/db-lab/scripts/verify_schema.py
输出：
    控制台 PASS/FAIL 摘要
    docs/报告素材/A3-ddl/schema-evidence.md（含 SHOW CREATE TABLE 全文）
"""

from __future__ import annotations

import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pymysql
import pylibseekdb as seekdb

REPO = Path("/mnt/f/db-lab")
SCHEMA = REPO / "sql" / "01_schema.sql"
EVIDENCE_DIR = REPO / "docs" / "报告素材" / "A3-ddl"
DATA_DIR = Path.home() / "seekdb-labs" / "app-data" / "schema_check.db"
DB = "schema_check"

EXPECTED_TABLES = [
    "roles",
    "users",
    "categories",
    "suppliers",
    "products",
    "product_suppliers",
    "stock_out_orders",
    "stock_out_items",
    "stock_in_orders",
    "stock_in_items",
    "stock_movements",
]

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, (" — " + detail) if detail and not ok else ""))


def split_statements(sql_text: str) -> list[str]:
    """去掉整行 -- 注释后按 ; 切分（本文件里没有字符串字面量含分号）。"""
    lines = [ln for ln in sql_text.splitlines() if not ln.strip().startswith("--")]
    body = "\n".join(lines)
    return [s.strip() for s in body.split(";") if s.strip()]


def expect_error(cur, name: str, sql: str, errnos: tuple[int, ...], exc_names: tuple[str, ...] = ()) -> None:
    try:
        cur.execute(sql)
    except Exception as exc:  # noqa: BLE001
        errno = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
        ok = (errno in errnos) or (type(exc).__name__ in exc_names)
        check(name, ok, "errno=%s %s" % (errno, type(exc).__name__))
        return
    check(name, False, "期望被拒绝，但执行成功了")


def zero_vector(dim: int = 512) -> str:
    return "[" + ",".join(["0"] * dim) + "]"


def main() -> int:
    if not SCHEMA.exists():
        print("找不到 schema：", SCHEMA)
        return 2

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

    print("== 1. 应用 schema ==")
    statements = split_statements(SCHEMA.read_text(encoding="utf-8"))
    for i, stmt in enumerate(statements, 1):
        try:
            cur.execute(stmt)
        except Exception as exc:  # noqa: BLE001
            print("DDL 失败（第 %d 条）:\n%s\n%s" % (i, stmt[:400], exc))
            return 1
    check("DDL 全部执行成功（%d 条语句）" % len(statements), True)

    print("== 2. 表清单 ==")
    cur.execute("SHOW TABLES")
    tables = sorted(r[0] for r in cur.fetchall())
    check("表数量 = %d" % len(EXPECTED_TABLES), tables == sorted(EXPECTED_TABLES), str(tables))

    print("== 3. 索引与向量/全文索引 ==")
    idx_rows: dict[str, list[tuple]] = {}
    for t in EXPECTED_TABLES:
        cur.execute("SHOW INDEX FROM %s" % t)
        idx_rows[t] = cur.fetchall()
    cur.execute("SHOW INDEX FROM products")
    pidx = {r[2]: r for r in cur.fetchall()}
    check("products 有向量索引 idx_products_vec", "idx_products_vec" in pidx)
    check("products 有全文索引 idx_products_ft", "idx_products_ft" in pidx)
    if "idx_products_vec" in pidx:
        check("向量索引类型为 VECTOR", str(pidx["idx_products_vec"][10]).upper() == "VECTOR",
              str(pidx["idx_products_vec"][10]))
    if "idx_products_ft" in pidx:
        check("全文索引类型为 FULLTEXT", str(pidx["idx_products_ft"][10]).upper() == "FULLTEXT",
              str(pidx["idx_products_ft"][10]))

    print("== 4. 灌入最小测试数据 ==")
    cur.execute("INSERT INTO roles (id, code, name, description) VALUES "
                "(1,'admin','管理员','全部权限'),(2,'operator','仓库操作员','出入库'),(3,'viewer','查询用户','只读')")
    cur.execute("INSERT INTO users (id, username, password_hash, salt, role_id, full_name) VALUES "
                "(1,'admin','h','s',1,'管理员'),(2,'op1','h','s',2,'操作员'),(3,'view1','h','s',3,'查询用户')")
    cur.execute("INSERT INTO categories (id, name) VALUES (1,'照明'),(2,'外设')")
    cur.execute("INSERT INTO suppliers (id, code, name) VALUES (1,'SUP001','示例供应商')")
    cur.execute(
        "INSERT INTO products (id, sku, name, description, category_id, price, stock, embedding) VALUES "
        "(1,'LT-001','宿舍便携LED小台灯','USB供电可夹床头',1,39.90,25,%s),"
        "(2,'KB-001','静音机械键盘','红轴静音适合宿舍',2,299.00,12,%s)" % (zero_vector(), zero_vector())
    )
    check("基础数据插入成功", True)

    print("== 5. 约束与异常（每一条都对应要求文档里的异常类型）==")
    # 商品信息无效 / 非法输入
    expect_error(cur, "价格不能为负（CHECK）", "INSERT INTO products (sku,name,description,category_id,price,stock,embedding) "
                 "VALUES ('X1','x','x',1,-1,1,%s)" % zero_vector(), (3819,))
    expect_error(cur, "库存不能为负（CHECK）", "INSERT INTO products (sku,name,description,category_id,price,stock,embedding) "
                 "VALUES ('X2','x','x',1,1,-1,%s)" % zero_vector(), (3819,))
    expect_error(cur, "SKU 唯一（UNIQUE）", "INSERT INTO products (sku,name,description,category_id,price,stock,embedding) "
                 "VALUES ('LT-001','重复','x',1,1,1,%s)" % zero_vector(), (1062,))
    expect_error(cur, "分类必须存在（FK 插入）", "INSERT INTO products (sku,name,description,category_id,price,stock,embedding) "
                 "VALUES ('X3','x','x',999,1,1,%s)" % zero_vector(), (1452,))
    expect_error(cur, "商品状态非法（ENUM）", "UPDATE products SET status='bad' WHERE id=1", (), ("DataError",))
    # 主数据被引用时禁止删除（FK 删除 RESTRICT）
    # 注意：必须先让 admin(user 1) 真的被引用，否则删除本就该成功（这里踩过一次坑）
    cur.execute("INSERT INTO stock_in_orders (id, order_no, order_type, supplier_id, created_by, status) "
                "VALUES (1,'IN-001','purchase',1,1,'draft')")
    expect_error(cur, "分类被引用不能删（FK 1451）", "DELETE FROM categories WHERE id=1", (1451,))
    expect_error(cur, "用户被引用不能删（FK 1451）", "DELETE FROM users WHERE id=1", (1451,))
    # 明细约束
    cur.execute("INSERT INTO stock_out_orders (id, order_no, order_type, created_by, status) VALUES (1,'OUT-001','sale',2,'draft')")
    cur.execute("INSERT INTO stock_out_items (order_id, product_id, qty, unit_price, amount) VALUES (1,1,2,39.90,79.80)")
    expect_error(cur, "出库数量必须 > 0（CHECK）",
                 "INSERT INTO stock_out_items (order_id, product_id, qty, unit_price, amount) VALUES (1,2,0,1,0)", (3819,))
    expect_error(cur, "同一单据同一商品只能一行（UNIQUE）",
                 "INSERT INTO stock_out_items (order_id, product_id, qty, unit_price, amount) VALUES (1,1,1,39.90,39.90)", (1062,))
    expect_error(cur, "明细商品必须存在（FK）",
                 "INSERT INTO stock_out_items (order_id, product_id, qty, unit_price, amount) VALUES (1,999,1,1,1)", (1452,))
    # 单据级联：删除草稿单，明细随之删除
    cur.execute("DELETE FROM stock_out_orders WHERE id=1")
    cur.execute("SELECT COUNT(*) FROM stock_out_items WHERE order_id=1")
    check("删除草稿单后明细级联删除（ON DELETE CASCADE）", cur.fetchone()[0] == 0)
    # 商品被流水引用后不可删
    cur.execute("INSERT INTO stock_movements (product_id, movement_type, qty_delta, qty_after, ref_type, operator_id) "
                "VALUES (1,'purchase_in',10,35,'stock_in',2)")
    expect_error(cur, "商品被流水引用不能删（FK 1451）", "DELETE FROM products WHERE id=1", (1451,))
    expect_error(cur, "流水变动量不能为 0（CHECK）",
                 "INSERT INTO stock_movements (product_id, movement_type, qty_delta, qty_after, ref_type, operator_id) "
                 "VALUES (1,'adjust',0,35,'manual',2)", (3819,))
    expect_error(cur, "退货单必须引用真实出库单（FK）",
                 "INSERT INTO stock_in_orders (order_no, order_type, source_out_order_id, created_by) "
                 "VALUES ('IN-900','return_in',999,2)", (1452,))

    print("== 5.1 ENUM 过滤回归（seekdb 缺陷：ENUM 不能进索引）==")
    # 回归 1：ENUM 列完全不在任何索引里，等值过滤必须可用
    cur.execute("SELECT COUNT(*) FROM stock_movements WHERE movement_type='purchase_in'")
    check("ENUM 等值过滤可用（movement_type）", cur.fetchone()[0] >= 1)
    cur.execute("SELECT COUNT(*) FROM stock_movements WHERE ref_type='stock_in' AND ref_id=1")
    check("ENUM + 普通列组合过滤可用（ref_type + ref_id）", True)
    cur.execute("SELECT COUNT(*) FROM stock_in_orders WHERE status='draft'")
    check("ENUM 等值过滤可用（订单 status）", cur.fetchone()[0] >= 1)
    # 回归 2：结构层面禁止 ENUM 列出现在任何索引中
    enum_cols = {"status", "order_type", "movement_type", "ref_type"}
    offenders = []
    for t in EXPECTED_TABLES:
        cur.execute("SHOW INDEX FROM %s" % t)
        for r in cur.fetchall():
            col = r[4]
            if col in enum_cols:
                offenders.append("%s.%s(%s)" % (t, r[2], col))
    check("ENUM 列未进入任何索引（结构性约束）", not offenders, "; ".join(offenders))

    print("== 6. 默认值与自动维护字段 ==")
    cur.execute("INSERT INTO products (sku,name,description,category_id,price,embedding) "
                "VALUES ('DF-001','默认值测试','x',1,9.9,%s)" % zero_vector())
    cur.execute("SELECT stock, safety_stock, status, created_at, image_url FROM products WHERE sku='DF-001'")
    row = cur.fetchone()
    check("stock 默认 0 / safety_stock 默认 10 / status 默认 on_sale / created_at 自动填充 / image_url 默认空",
          row[0] == 0 and row[1] == 10 and row[2] == "on_sale" and row[3] is not None and row[4] == "", str(row))

    print("== 7. 生成证据文件 ==")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# A3 建表脚本验证证据",
        "",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "- 引擎：seekdb 1.4.0.post1（OceanBase MySQL 兼容模式）",
        "- 脚本：`sql/01_schema.sql`（%d 条 DDL 语句，%d 张表）" % (len(statements), len(EXPECTED_TABLES)),
        "- 测试库：`%s`（独立于应用库，可反复重建）" % DB,
        "",
        "## 1. 断言结果",
        "",
        "| # | 断言 | 结果 | 备注 |",
        "| --- | --- | --- | --- |",
    ]
    for i, (name, ok, detail) in enumerate(results, 1):
        lines.append("| %d | %s | %s | %s |" % (i, name, "PASS" if ok else "**FAIL**", detail.replace("|", "/")))
    lines += ["", "## 2. 表与索引清单", ""]
    for t in EXPECTED_TABLES:
        names = sorted({r[2] for r in idx_rows[t]})
        lines.append("- `%s`：索引 %s" % (t, ", ".join("`%s`" % n for n in names)))
    lines += ["", "## 3. SHOW CREATE TABLE 全文", ""]
    for t in EXPECTED_TABLES:
        cur.execute("SHOW CREATE TABLE %s" % t)
        ddl = cur.fetchone()[1]
        lines += ["### %s" % t, "", "```sql", ddl, "```", ""]
    ev = EVIDENCE_DIR / "schema-evidence.md"
    ev.write_text("\n".join(lines), encoding="utf-8")
    print("  证据写入：", ev)

    conn.close()
    inst.close()

    failed = [r for r in results if not r[1]]
    print("\n==== 汇总：%d 项断言，%d 通过，%d 失败 ====" % (len(results), len(results) - len(failed), len(failed)))
    for name, _, detail in failed:
        print("  FAIL:", name, "|", detail)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
