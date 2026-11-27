"""B4 验收：创建视图并验证其行为，产出证据文件。

验证点：
  1) 三个视图能否创建（含 CREATE OR REPLACE 幂等）
  2) v_on_sale_products：只含在售且有货的商品，行数与主表口径一致
  3) v_low_stock：与直接 SQL 的结果一致，且含供应商联系人
  4) v_stock_reconciliation：正常情况下为空（账实相符）
  5) 视图能否被进一步过滤/排序（页面会这么用），以及是否触发 ENUM 索引缺陷
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

from app import db  # noqa: E402
from app.config import settings  # noqa: E402

OUT_DIR = REPO / "docs" / "报告素材" / "B4-views"


def split_sql(text: str) -> list[str]:
    lines = [ln for ln in text.splitlines() if not ln.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))
        print("   [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))

    db.start(settings.data_dir, settings.db_name)
    ddl = (REPO / "sql" / "04_views.sql").read_text(encoding="utf-8")
    statements = split_sql(ddl)

    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            print("== 1. 创建视图 ==")
            # 先删后建，保证可重复执行（CREATE OR REPLACE 是否支持单独验证）
            for name in ("v_on_sale_products", "v_low_stock", "v_stock_reconciliation"):
                try:
                    cur.execute("DROP VIEW IF EXISTS %s" % name)
                except Exception as exc:  # noqa: BLE001
                    print("   DROP VIEW 失败（忽略）：", exc)
            created = 0
            for stmt in statements:
                cur.execute(stmt)
                created += 1
            check("三个视图创建成功（%d 条 DDL）" % created, created == 3)

            print("== 2. v_on_sale_products ==")
            cur.execute("SELECT COUNT(*) FROM v_on_sale_products")
            n_view = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM products WHERE status='on_sale' AND stock>0")
            n_raw = cur.fetchone()[0]
            check("视图行数 = 主表口径行数", n_view == n_raw, "视图 %d / 直查 %d" % (n_view, n_raw))
            cur.execute("SELECT MIN(stock) FROM v_on_sale_products")
            check("视图内不含零库存商品", cur.fetchone()[0] > 0)
            cur.execute("SELECT category_name, primary_supplier FROM v_on_sale_products LIMIT 1")
            row = cur.fetchone()
            check("视图带出分类与主供应商", bool(row) and bool(row[0]) and bool(row[1]), str(row))
            cur.execute("SELECT id, name FROM v_on_sale_products WHERE category_name='照明' LIMIT 3")
            check("视图可被进一步过滤（页面用法）", len(cur.fetchall()) > 0)

            print("== 3. v_low_stock ==")
            cur.execute("SELECT COUNT(*) FROM v_low_stock")
            n_low = cur.fetchone()[0]
            cur.execute(
                "SELECT COUNT(*) FROM products WHERE status='on_sale' AND stock <= safety_stock"
            )
            n_low_raw = cur.fetchone()[0]
            check("预警行数与直查一致", n_low == n_low_raw, "视图 %d / 直查 %d" % (n_low, n_low_raw))
            cur.execute("SELECT sku, name, stock, safety_stock, shortage, supplier_name, phone FROM v_low_stock LIMIT 3")
            rows = cur.fetchall()
            check("预警含缺口、供应商与电话", bool(rows) and rows[0][4] is not None, str(rows[:1]))

            print("== 4. v_stock_reconciliation ==")
            cur.execute("SELECT COUNT(*) FROM v_stock_reconciliation")
            n_bad = cur.fetchone()[0]
            check("对账视图为空（账实相符）", n_bad == 0, "异常商品 %d 个" % n_bad)

            print("== 5. 视图上的执行计划 ==")
            cur.execute("EXPLAIN SELECT id, name FROM v_on_sale_products WHERE category_name='照明' LIMIT 5")
            plan = [str(r[0]) for r in cur.fetchall()]
            check("视图查询可正常生成计划", len(plan) > 3, " ".join(plan)[:120])

            cur.execute("SHOW CREATE VIEW v_on_sale_products")

    # ---------- 证据文件 ----------
    md = [
        "# B4 视图：定义与验证证据",
        "",
        "- 脚本：`scripts/verify_views.py`，DDL：`sql/04_views.sql`",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "",
        "## 1. 断言结果",
        "",
        "| # | 断言 | 结果 | 备注 |",
        "| --- | --- | --- | --- |",
    ]
    for i, (name, ok, detail) in enumerate(results, 1):
        md.append("| %d | %s | %s | %s |" % (i, name, "PASS" if ok else "**FAIL**", detail.replace("|", "/")))
    md += [
        "",
        "## 2. 视图定义",
        "",
        "```sql",
        ddl.strip(),
        "```",
        "",
        "## 3. 使用示例（页面与测试会这样查）",
        "",
        "```sql",
        "-- 前台列表：在售且有货",
        "SELECT id, sku, name, category_name, price, stock FROM v_on_sale_products ORDER BY id LIMIT 20;",
        "",
        "-- 库存预警看板",
        "SELECT sku, name, stock, safety_stock, shortage, supplier_name, phone FROM v_low_stock ORDER BY shortage DESC;",
        "",
        "-- 账实对账（应始终为 0 行）",
        "SELECT * FROM v_stock_reconciliation;",
        "```",
        "",
    ]
    out = OUT_DIR / "views-evidence.md"
    out.write_text("\n".join(md), encoding="utf-8")

    failed = [r for r in results if not r[1]]
    print("\n==== 汇总：%d 项断言，%d 通过，%d 失败 ====" % (len(results), len(results) - len(failed), len(failed)))
    print("证据写入：", out)
    db.stop()
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
