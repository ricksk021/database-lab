"""A4：索引设计的 EXPLAIN 对照实验。

做法：同一条 SQL 跑两次——默认（优化器可用索引）与 `IGNORE INDEX (...)`（强制不用索引），
对比执行计划里的 OPERATOR / NAME 与优化器估算，并测 5 次的中位耗时（仅作参考：
当前数据量 200 行，耗时差异主要体现为估算行数差异，真实性能差异留给 G6 的大数据量测试）。

输出：docs/报告素材/A4-index/explain-evidence.md
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.embedding import encode_query  # noqa: E402

OUT_DIR = REPO / "docs" / "报告素材" / "A4-index"

# (标签, SQL, 要忽略的索引名)
CASES: list[tuple[str, str, str | None]] = [
    (
        "按分类查商品（idx_products_category）",
        "SELECT id, name, price FROM products WHERE category_id = 1",
        "idx_products_category",
    ),
    (
        "按 SKU 精确查（uq_products_sku）",
        "SELECT id, name FROM products WHERE sku = 'LT-001'",
        "uq_products_sku",
    ),
    (
        "流水按商品+时间倒序（idx_mv_product_time）",
        "SELECT id, qty_delta, created_at FROM stock_movements WHERE product_id = 1 "
        "ORDER BY created_at DESC LIMIT 10",
        "idx_mv_product_time",
    ),
    (
        "流水按时间范围（idx_mv_created_at）",
        "SELECT COUNT(*) FROM stock_movements WHERE created_at >= '2026-11-01 00:00:00'",
        "idx_mv_created_at",
    ),
    (
        "出库单按创建人（idx_out_created_by）",
        "SELECT id, order_no FROM stock_out_orders WHERE created_by = 3",
        "idx_out_created_by",
    ),
    (
        "入库明细按商品（idx_in_items_product）",
        "SELECT COUNT(*) FROM stock_in_items WHERE product_id = 5",
        "idx_in_items_product",
    ),
    (
        "单据按单号（uq_in_order_no）",
        "SELECT id FROM stock_in_orders WHERE order_no = 'IN20261125001'",
        "uq_in_order_no",
    ),
    (
        "商品名模糊匹配（无索引可用，预期全表扫）",
        "SELECT id FROM products WHERE name LIKE '%台灯%'",
        None,
    ),
    (
        "按状态过滤（ENUM 低选择性，故意不建索引）",
        "SELECT COUNT(*) FROM products WHERE status = 'on_sale'",
        None,
    ),
]


def explain(cur, sql: str) -> dict:
    cur.execute("EXPLAIN " + sql)
    lines = [str(r[0]) for r in cur.fetchall()]
    ops, name = [], ""
    for ln in lines:
        s = ln.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) >= 3 and cells[1] and cells[1] not in ("OPERATOR", "ID"):
            ops.append(cells[1])
            if not name and len(cells) > 2:
                name = cells[2]
    return {"plan_lines": lines, "operators": ops, "index_name": name}


def timed(cur, sql: str, rounds: int = 5) -> float:
    samples = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        cur.execute(sql)
        cur.fetchall()
        samples.append((time.perf_counter() - t0) * 1000)
    return round(statistics.median(samples), 3)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    db.start(settings.data_dir, settings.db_name)
    rows_out = []

    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            for label, sql, ignore in CASES:
                with_idx = explain(cur, sql)
                ms_with = timed(cur, sql)
                if ignore:
                    sql_no = sql.replace(" FROM ", " FROM ", 1)
                    # 把 IGNORE INDEX 插到表名之后：SELECT ... FROM products IGNORE INDEX (x) WHERE ...
                    # 用简单方式处理：在第一个 WHERE/ORDER/GROUP/LIMIT 之前插入
                    import re

                    m = re.search(r"\b(FROM\s+)([A-Za-z_][A-Za-z0-9_]*)", sql_no)
                    assert m, sql_no
                    sql_no = sql_no[: m.end(2)] + " IGNORE INDEX (%s)" % ignore + sql_no[m.end(2):]
                    no_idx = explain(cur, sql_no)
                    ms_without = timed(cur, sql_no)
                else:
                    sql_no = sql
                    no_idx = with_idx
                    ms_without = ms_with
                rows_out.append(
                    {
                        "label": label,
                        "sql": sql,
                        "ignore_index": ignore,
                        "plan_with_index": " -> ".join(with_idx["operators"]),
                        "index_with": with_idx["index_name"],
                        "plan_without_index": " -> ".join(no_idx["operators"]) if ignore else "（无索引可用，同一计划）",
                        "index_without": no_idx["index_name"] if ignore else "-",
                        "ms_with": ms_with,
                        "ms_without": ms_without,
                        "raw_with": with_idx["plan_lines"],
                        "raw_without": no_idx["plan_lines"],
                    }
                )
                print("%-40s %s%s" % (label, " -> ".join(with_idx["operators"]),
                                       ("  || 无索引: " + " -> ".join(no_idx["operators"])) if ignore else ""))

            # 向量 / 全文检索的计划
            qvec = db.vector_literal(encode_query("适合宿舍用的便携小台灯"))
            vec_sql = (
                "SELECT p.id, p.name, l2_distance(p.embedding, '%s') AS d FROM products p "
                "WHERE p.status='on_sale' AND p.stock>0 ORDER BY d APPROXIMATE LIMIT 5" % qvec
            )
            vec_plan = explain(cur, vec_sql)
            ft_sql = (
                "SELECT id FROM products WHERE MATCH(name, description) AGAINST('台灯' IN NATURAL LANGUAGE MODE)"
            )
            ft_plan = explain(cur, ft_sql)

            cur.execute("SHOW INDEX FROM products")
            prod_idx = [list(r) for r in cur.fetchall()]
            cur.execute("SHOW INDEX FROM stock_movements")
            mv_idx = [list(r) for r in cur.fetchall()]
            # 数据量从库里实时取，避免写死数字后随种子数据变化而漂移
            cur.execute("SELECT COUNT(*) FROM products")
            n_products = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM stock_movements")
            n_movements = cur.fetchone()[0]
            cur.execute("SELECT (SELECT COUNT(*) FROM stock_in_orders) + (SELECT COUNT(*) FROM stock_out_orders)")
            n_orders = cur.fetchone()[0]

    # ---------------- 证据文件 ----------------
    md = [
        "# A4 索引设计证据：EXPLAIN 对照实验",
        "",
        "- 生成脚本：`scripts/explain_index.py`",
        "- 数据量（实时读取）：商品 %d 条、流水 %d 条、单据 %d 张" % (n_products, n_movements, n_orders),
        "- 对照方式：同一 SQL 用默认计划 vs `IGNORE INDEX (...)` 强制全表扫描",
        "- 计时说明：每次查询跑 5 次取中位数；当前数据量小，**耗时差异不具统计意义**，",
        "  真正的性能对比放在 G6（大数据量仿真）。本证据的价值在于**执行计划**（走没走索引、估算行数）。",
        "",
        "## 1. 对照结果",
        "",
        "| # | 查询 | 默认计划 | 用到的索引 | 禁用索引后的计划 | 估算行数(默认) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for i, r in enumerate(rows_out, 1):
        est = ""
        for ln in r["raw_with"]:
            if ln.strip().startswith("|0") or ln.strip().startswith("|1"):
                cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                if len(cells) >= 5:
                    est = cells[3]
                    break
        md.append(
            "| %d | %s | %s | `%s` | %s | %s |"
            % (i, r["label"], r["plan_with_index"] or "-", r["index_with"] or "-",
               r["plan_without_index"], est)
        )

    md += ["", "## 2. 向量索引与全文索引的执行计划", ""]
    md.append("**语义检索**（BGE 向量 + HNSW）：")
    md.append("```")
    md.extend(vec_plan["plan_lines"][:8])
    md.append("```")
    md.append("")
    md.append("**全文检索**（ik 分词）：")
    md.append("```")
    md.extend(ft_plan["plan_lines"][:8])
    md.append("```")

    md += ["", "## 3. 索引清单快照（products / stock_movements）", ""]
    md.append("| 表 | 索引 | 列 | 类型 |")
    md.append("| --- | --- | --- | --- |")
    for r in prod_idx:
        md.append("| products | `%s` | %s | %s |" % (r[2], r[4], r[10]))
    for r in mv_idx:
        md.append("| stock_movements | `%s` | %s | %s |" % (r[2], r[4], r[10]))

    md += ["", "## 4. 原始 EXPLAIN 输出", ""]
    for i, r in enumerate(rows_out, 1):
        md += ["### %d) %s" % (i, r["label"]), "", "```sql", r["sql"] + ";", "```", "", "默认计划：", "```"]
        md.extend(r["raw_with"])
        md.append("```")
        if r["ignore_index"]:
            md += ["禁用 `%s` 后的计划：" % r["ignore_index"], "```"]
            md.extend(r["raw_without"])
            md.append("```")
        md.append("")

    out = OUT_DIR / "explain-evidence.md"
    out.write_text("\n".join(md), encoding="utf-8")
    (OUT_DIR / "explain-summary.json").write_text(
        json.dumps(rows_out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\n证据写入：", out)
    db.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
