"""M2：REFRESH 的成本与数据量的关系。

要回答：
  ① 预热后一次 REFRESH 到底多久（M1 里出现 0.6~0.8s，与早先在 Windows 上测到的 ~5s 差很多）；
  ② 成本随商品数怎么涨（200 → 1000 → 5000）；
  ③ 没有新数据时刷新是否也要花同样时间（区分"固定开销"与"按数据量"）；
  ④ 单行 UPDATE 本身的成本（写路径基准）。

方法：在数据库副本上逐级插入合成商品（随机 512 维向量，内容与成本无关），
每一级连测 3 次刷新，报告逐次值与中位数；再测一次"紧接着再刷一次"（零增量）。
"""

from __future__ import annotations

import random
import statistics
import sys
import time
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from probe_common import cleanup, prepare_copy  # noqa: E402

TMP = prepare_copy("m2_refresh_cost.db")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402

RNG = random.Random(20261127)


def count_products(cur) -> int:
    cur.execute("SELECT COUNT(*) FROM products")
    return int(cur.fetchone()[0])


def refresh_ms(cur) -> float:
    t0 = time.perf_counter()
    cur.execute("CALL dbms_index_manager.REFRESH()")
    return (time.perf_counter() - t0) * 1000


def insert_synthetic(cur, n: int) -> None:
    """插入 n 条合成商品（随机向量；内容不影响刷新成本）。"""
    base = RNG.randint(100000, 999999)
    rows = []
    for i in range(n):
        vec = "[" + ",".join("%.6f" % RNG.uniform(-1, 1) for _ in range(512)) + "]"
        rows.append(("SYN-%d-%d" % (base, i), "合成商品%d" % i, "合成描述", 1, 9.9, 1, 1, "on_sale", vec))
    for start in range(0, len(rows), 200):
        batch = rows[start:start + 200]
        cur.executemany(
            "INSERT INTO products (sku, name, description, category_id, price, stock, safety_stock, "
            "status, embedding) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            batch,
        )


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    results: list[dict] = []
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            n0 = count_products(cur)
            print("起始商品数：", n0)
            # 冷启动第一次刷新（刚打开副本，索引需要建立）
            cold = refresh_ms(cur)
            print("冷启动第一次 REFRESH：%.2fs" % (cold / 1000))

            # 逐级：先插到目标量，**再立即测**（不能先插完再统一测，否则每级量的都是最终行数）
            for target in (n0, 1000, 5000):
                need = target - count_products(cur)
                if need > 0:
                    t0 = time.perf_counter()
                    insert_synthetic(cur, need)
                    print("插入 %d 条合成商品，耗时 %.2fs" % (need, time.perf_counter() - t0))
                n = count_products(cur)
                times = [refresh_ms(cur) for _ in range(3)]
                noop = refresh_ms(cur)
                results.append({"n": n, "times": times, "noop": noop})
                print("商品 %5d：刷新 %s ms，中位数 %.0f ms；零增量再刷 %.0f ms"
                      % (n, ["%.0f" % t for t in times], statistics.median(times), noop))

            # 单行 UPDATE 的成本（写路径基准，不含刷新）
            cur.execute("SELECT id FROM products ORDER BY id LIMIT 1")
            pid = cur.fetchone()[0]
            vec = "[" + ",".join("%.6f" % RNG.uniform(-1, 1) for _ in range(512)) + "]"
            t0 = time.perf_counter()
            cur.execute("UPDATE products SET embedding=%s WHERE id=%s", (vec, pid))
            single_write_ms = (time.perf_counter() - t0) * 1000
            print("单行 UPDATE（不刷新）：%.1f ms" % single_write_ms)

    out = REPO / "docs" / "报告素材" / "M1-M3-index-latency"
    out.mkdir(parents=True, exist_ok=True)
    lines = [
        "# M2：REFRESH 成本 vs 商品数",
        "",
        "- 脚本：`scripts/probe_m2_refresh_cost.py`，数据库副本，合成商品只为增加行数（向量随机）",
        "- 每级连测 3 次，另测一次『紧接着再刷』（零增量的固定开销）",
        "",
        "| 商品数 | 第1次 | 第2次 | 第3次 | 中位数 | 零增量再刷 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        t = r["times"]
        lines.append("| %d | %.0f ms | %.0f ms | %.0f ms | **%.0f ms** | %.0f ms |"
                     % (r["n"], t[0], t[1], t[2], statistics.median(t), r["noop"]))
    lines += [
        "",
        "- 冷启动首次 REFRESH：**%.2f s**（刚打开副本、索引需要建立）" % (cold / 1000),
        "- 单行 UPDATE（不走刷新）：**%.1f ms**" % single_write_ms,
        "",
        "> 注意：本机在 WSL(Ubuntu 24.04) + seekdb 1.4.0.post1 下测得；"
        "早先在 Windows + pylibseekdb 1.4.1 上测到过 ~5s，两者不能混用。",
        "",
    ]
    (out / "m2-refresh-cost.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n证据写入：", out / "m2-refresh-cost.md")
    cleanup(TMP)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
