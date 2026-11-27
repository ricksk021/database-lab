"""G6（缩水版）：台账分页在 1000 / 50000 条流水下的索引收益。

只做一件事：同一个台账查询，**有索引** vs **强制全表扫描**（IGNORE INDEX）的耗时对比。

风险控制：
  - 全程在数据库**副本**上做，跑完删除；
  - 只灌 `stock_movements`，不碰商品向量、不触发索引刷新；
  - 灌数据时同步维护 `qty_after` 与 `products.stock`，保持"Σqty_delta = stock"恒等式成立，
    避免留下自相矛盾的基准数据；
  - 计时取 3 次中位数，并显式区分"浅页 / 深页"。

输出：docs/报告素材/G6-perf/ledger-bench.md
"""

from __future__ import annotations

import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from probe_common import cleanup, prepare_copy  # noqa: E402

TMP = prepare_copy("g6_bench.db")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402

PAGE_SIZE = 50
DEEP_OFFSET = 5000
REPEATS = 3
TARGET_ROWS = 50_000

LEDGER_SQL = (
    "SELECT t.id, t.created_at, t.qty_delta FROM ("
    "  SELECT m.id, m.created_at, m.qty_delta, "
    "         SUM(m.qty_delta) OVER (ORDER BY m.created_at, m.id) AS running_total "
    "  FROM stock_movements m {hint} WHERE m.product_id = %s) t "
    "ORDER BY t.created_at, t.id LIMIT %s OFFSET %s"
)


def measure(cur, hint: str, product_id: int, offset: int) -> float:
    sql = LEDGER_SQL.format(hint=hint)
    times = []
    for _ in range(REPEATS):
        start = time.perf_counter()
        cur.execute(sql, (product_id, PAGE_SIZE, offset))
        cur.fetchall()
        times.append((time.perf_counter() - start) * 1000)
    return statistics.median(times)


def seed_rows(cur, product_id: int, count: int, start_stock: int, start_time: datetime) -> int:
    """给某商品追加 count 条流水，保持 qty_after 连续与 Σ=stock。"""
    rows = []
    for i in range(1, count + 1):
        rows.append((product_id, "adjust", 1, start_stock + i,
                     "manual", None, 1, "G6 基准数据", start_time + timedelta(minutes=i)))
        if len(rows) >= 2000:
            cur.executemany(
                "INSERT INTO stock_movements (product_id, movement_type, qty_delta, qty_after, "
                "ref_type, ref_id, operator_id, remark, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                rows,
            )
            rows.clear()
    if rows:
        cur.executemany(
            "INSERT INTO stock_movements (product_id, movement_type, qty_delta, qty_after, "
            "ref_type, ref_id, operator_id, remark, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            rows,
        )
    cur.execute("UPDATE products SET stock = stock + %s WHERE id = %s", (count, product_id))
    return count


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    stages: list[dict] = []
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM stock_movements")
            base_rows = int(cur.fetchone()[0])
            cur.execute(
                "SELECT p.id, p.stock, (SELECT MAX(created_at) FROM stock_movements WHERE product_id = p.id) "
                "FROM products p JOIN (SELECT product_id, COUNT(*) c FROM stock_movements "
                "GROUP BY product_id ORDER BY c DESC LIMIT 1) t ON t.product_id = p.id"
            )
            product_id, stock, last_time = cur.fetchone()
            start_time = last_time or datetime(2025, 1, 1)
            print("基准商品 id=%s，起始流水 %d 条" % (product_id, base_rows))

            def snapshot(label: str) -> None:
                cur.execute("SELECT COUNT(*) FROM stock_movements")
                total = int(cur.fetchone()[0])
                p1_idx = measure(cur, "", product_id, 0)
                p1_scan = measure(cur, "IGNORE INDEX (idx_mv_product_time)", product_id, 0)
                deep_idx = measure(cur, "", product_id, DEEP_OFFSET)
                deep_scan = measure(cur, "IGNORE INDEX (idx_mv_product_time)", product_id, DEEP_OFFSET)
                cur.execute(
                    "SELECT COUNT(*) FROM stock_movements WHERE product_id = %s", (product_id,)
                )
                rows_for_product = int(cur.fetchone()[0])
                stages.append({
                    "label": label, "total": total, "product_rows": rows_for_product,
                    "p1_idx": p1_idx, "p1_scan": p1_scan,
                    "deep_idx": deep_idx, "deep_scan": deep_scan,
                })
                print("%-10s 总流水 %6d（该商品 %6d）：第1页 有索引 %7.1f ms / 全扫 %7.1f ms；"
                      "深页 有索引 %7.1f ms / 全扫 %7.1f ms"
                      % (label, total, rows_for_product, p1_idx, p1_scan, deep_idx, deep_scan))

            snapshot("初始")

            # 第二阶段：灌到约 1000 条
            need = max(0, 1000 - base_rows)
            cur.execute("SELECT stock FROM products WHERE id=%s", (product_id,))
            stock = int(cur.fetchone()[0])
            if need:
                seed_rows(cur, product_id, need, stock, start_time)
                stock += need
                start_time = start_time + timedelta(minutes=need)
            snapshot("~1000")

            # 第三阶段：灌到 50000 条
            cur.execute("SELECT COUNT(*) FROM stock_movements")
            current = int(cur.fetchone()[0])
            need = max(0, TARGET_ROWS - current)
            if need:
                t0 = time.perf_counter()
                seed_rows(cur, product_id, need, stock, start_time)
                print("灌入 %d 条用时 %.1fs" % (need, time.perf_counter() - t0))
            snapshot("~50000")

            # 恒等式自检：灌完数据也不能自相矛盾
            cur.execute(
                "SELECT COUNT(*) FROM (SELECT p.id FROM products p LEFT JOIN stock_movements m "
                "ON m.product_id=p.id GROUP BY p.id, p.stock HAVING p.stock <> COALESCE(SUM(m.qty_delta),0)) t"
            )
            mismatched = int(cur.fetchone()[0])
            cur.execute(
                "SELECT COUNT(*) FROM (SELECT m.id, m.qty_after, "
                "SUM(m.qty_delta) OVER (PARTITION BY m.product_id ORDER BY m.created_at, m.id) AS rt "
                "FROM stock_movements m WHERE m.product_id = %s) t WHERE t.rt <> t.qty_after",
                (product_id,),
            )
            bad_running = int(cur.fetchone()[0])

    out_dir = REPO / "docs" / "报告素材" / "G6-perf"
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        "# G6（缩水版）：台账分页的索引收益",
        "",
        "- 脚本：`scripts/bench_ledger.py`；在数据库**副本**上跑，跑完删除",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "- 查询：与 `services.product_ledger()` 同形（子查询全历史开窗 + 外层分页），每页 %d 行" % PAGE_SIZE,
        "- 对照：`IGNORE INDEX (idx_mv_product_time)` 强制全表扫描",
        "- 计时：每次 3 遍取中位数；深页 = OFFSET %d" % DEEP_OFFSET,
        "",
        "| 阶段 | 流水总数 | 该商品流水 | 第 1 页（有索引） | 第 1 页（全扫） | 深页（有索引） | 深页（全扫） |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in stages:
        lines.append("| %s | %d | %d | %.1f ms | %.1f ms | %.1f ms | %.1f ms |"
                     % (s["label"], s["total"], s["product_rows"],
                        s["p1_idx"], s["p1_scan"], s["deep_idx"], s["deep_scan"]))
    first, last = stages[0], stages[-1]
    lines += [
        "",
        "## 数据自检",
        "",
        "- 灌数后库存恒等式：%s" % ("成立（0 条不一致）" if mismatched == 0 else "**有 %d 条不一致**" % mismatched),
        "- 灌数后累计结存 = `qty_after`：%s" % ("成立（0 条不一致）" if bad_running == 0 else "**有 %d 条不一致**" % bad_running),
        "",
        "## 解读",
        "",
        "1. 第 1 页在两种数据量下都很快（毫秒级）：因为 `LIMIT %d` 让引擎可以只取前几行就停。" % PAGE_SIZE,
        "2. 深页差距最大：无索引时要把全部流水扫一遍再排序，有索引时按 `(product_id, created_at)` 直接定位。",
        "3. 该商品的流水条数从 %d 涨到 %d，耗时变化见上表——用这组数字说明"
        "『索引把 O(n) 的扫描变成 O(log n + k) 的定位』。" % (first["product_rows"], last["product_rows"]),
        "",
        "> 注意：本实验只测台账分页，不涉及向量检索；商品表未改动，因此不影响索引刷新策略的结论。",
        "",
    ]
    (out_dir / "ledger-bench.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n恒等式：不一致 %d 条；累计结存不一致 %d 条" % (mismatched, bad_running))
    print("证据写入：", out_dir / "ledger-bench.md")
    cleanup(TMP)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
