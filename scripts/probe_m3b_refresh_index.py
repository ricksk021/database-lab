"""M3b：细粒度刷新 refresh_index 与向量索引任务视图。

M3 的发现：
  - dbms_index_manager.REFRESH() 无参（带任何参数都报 1318），即"全量刷新"；
  - 但存在 oceanbase.refresh_index(idx_name, table_name, idx_vector_col, refresh_threshold, refresh_type)；
  - 还有 DBA_OB_VECTOR_INDEX_TASKS / _HISTORY、__all_virtual_vector_index_info 等视图。

本脚本要搞清楚：
  1) refresh_index 的参数含义（逐个试探，报错原文为准）；
  2) 索引视图里能读到什么（同步模式、最近刷新、增量条数…）——这决定我们能否"监控索引新鲜度"；
  3) 细粒度刷新是否比 REFRESH() 更快。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from probe_common import cleanup, prepare_copy  # noqa: E402

TMP = prepare_copy("m3b_api.db")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402


def show(cur, label, sql):
    try:
        cur.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchall() if cur.description else []
        print("\n[OK] %s\n     cols: %s" % (label, cols))
        for r in rows[:6]:
            print("     ", r)
        return rows
    except Exception as exc:  # noqa: BLE001
        print("\n[FAIL] %s -> %s: %s" % (label, type(exc).__name__, str(exc)[:200]))
        return None


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    findings: list[tuple[str, bool, str]] = []
    view_dump: list[str] = []
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            print("== 1. 向量索引信息视图 ==")
            rows = show(cur, "__all_virtual_vector_index_info", "SELECT * FROM oceanbase.__all_virtual_vector_index_info")
            if rows:
                view_dump.append("__all_virtual_vector_index_info 共 %d 行，字段数 %d" % (len(rows), len(rows[0])))

            print("\n== 2. 索引任务视图 ==")
            tasks = show(cur, "DBA_OB_VECTOR_INDEX_TASKS", "SELECT * FROM oceanbase.DBA_OB_VECTOR_INDEX_TASKS")
            hist = show(
                cur, "DBA_OB_VECTOR_INDEX_TASK_HISTORY",
                "SELECT * FROM oceanbase.DBA_OB_VECTOR_INDEX_TASK_HISTORY ORDER BY 1 DESC LIMIT 5",
            )
            view_dump.append("任务表行数：当前 %s，历史 %s"
                             % (len(tasks or []), len(hist or [])))

            print("\n== 3. SHOW CREATE PROCEDURE oceanbase.refresh_index ==")
            show(cur, "SHOW CREATE PROCEDURE", "SHOW CREATE PROCEDURE oceanbase.refresh_index")

            print("\n== 4. refresh_index 参数试探（5 个参数）==")
            # 先拿到真实的索引名/表名/向量列名
            cur.execute("SHOW INDEX FROM products")
            idx_names = sorted({r[2] for r in cur.fetchall()})
            print("     products 上的索引：", idx_names)

            attempts = [
                ("(索引,表,列,0,'full')",
                 "CALL oceanbase.refresh_index('idx_products_vec','products','embedding',0,'full')"),
                ("(索引,表,列,0,'incremental')",
                 "CALL oceanbase.refresh_index('idx_products_vec','products','embedding',0,'incremental')"),
                ("(索引,表,列,100,'full')",
                 "CALL oceanbase.refresh_index('idx_products_vec','products','embedding',100,'full')"),
                ("(索引,表,列,0,'')",
                 "CALL oceanbase.refresh_index('idx_products_vec','products','embedding',0,'')"),
                ("(空索引名,表,列,0,'full')",
                 "CALL oceanbase.refresh_index('','products','embedding',0,'full')"),
            ]
            for label, sql in attempts:
                t0 = time.perf_counter()
                try:
                    cur.execute(sql)
                    ms = (time.perf_counter() - t0) * 1000
                    print("  [OK]   %-34s %8.1f ms" % (label, ms))
                    findings.append((label, True, "%.1f ms" % ms))
                except Exception as exc:  # noqa: BLE001
                    msg = str(exc)[:130]
                    print("  [FAIL] %-34s %s" % (label, msg))
                    findings.append((label, False, msg))

            print("\n== 5. 对比：全量 REFRESH() 的耗时（同一次连接内）==")
            for i in range(3):
                t0 = time.perf_counter()
                cur.execute("CALL dbms_index_manager.REFRESH()")
                print("     第 %d 次 REFRESH(): %.1f ms" % (i + 1, (time.perf_counter() - t0) * 1000))

            print("\n== 6. 刷新后再看任务视图（是否有记录）==")
            hist2 = show(
                cur, "刷新后的 TASK_HISTORY",
                "SELECT * FROM oceanbase.DBA_OB_VECTOR_INDEX_TASK_HISTORY ORDER BY 1 DESC LIMIT 5",
            )
            view_dump.append("刷新后历史任务行数：%s" % len(hist2 or []))

    out = REPO / "docs" / "报告素材" / "M1-M3-index-latency"
    out.mkdir(parents=True, exist_ok=True)
    lines = [
        "# M3b：细粒度刷新 refresh_index 探测",
        "",
        "- 脚本：`scripts/probe_m3b_refresh_index.py`（数据库副本）",
        "- 背景：`dbms_index_manager.REFRESH()` 无参、全量；库中存在 5 参数的 `oceanbase.refresh_index`",
        "",
        "## 调用试探",
        "",
        "| 调用形式 | 结果 | 说明 |",
        "| --- | --- | --- |",
    ]
    for label, ok, detail in findings:
        lines.append("| %s | %s | %s |" % (label, "成功" if ok else "失败", detail.replace("|", "/")))
    lines += ["", "## 视图观测", ""] + ["- %s" % v for v in view_dump]
    lines.append("")
    (out / "m3b-refresh-index.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n证据写入：", out / "m3b-refresh-index.md")
    cleanup(TMP)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
