"""M3：dbms_index_manager 到底提供哪些接口？有没有"按表/按索引"的细粒度刷新？

方法（只读 + 试探调用，跑在副本上）：
  1) 从 information_schema.routines / parameters 读出该包里所有存储过程的**真实签名**；
  2) SHOW CREATE PROCEDURE 看实现方式；
  3) 逐个尝试带参数的调用形式，记录成功/失败与报错原文——不靠猜。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from probe_common import cleanup, prepare_copy  # noqa: E402

TMP = prepare_copy("m3_api.db")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402


def show(cur, label, sql):
    try:
        cur.execute(sql)
        rows = cur.fetchall() if cur.description else []
        cols = [d[0] for d in cur.description] if cur.description else []
        print("\n[OK] %s" % label)
        print("     cols:", cols)
        for r in rows[:20]:
            print("     ", r)
        return rows
    except Exception as exc:  # noqa: BLE001
        print("\n[FAIL] %s -> %s: %s" % (label, type(exc).__name__, str(exc)[:160]))
        return None


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    findings: list[tuple[str, bool, str]] = []
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            print("== 1. 包里有哪些存储过程 ==")
            rows = show(
                cur,
                "information_schema.routines（名字含 INDEX/REFRESH）",
                "SELECT routine_schema, routine_name, routine_type, created, last_altered "
                "FROM information_schema.routines "
                "WHERE routine_name LIKE '%REFRESH%' OR routine_name LIKE '%INDEX%' "
                "ORDER BY routine_schema, routine_name",
            )
            if rows:
                findings.append(("列出 REFRESH/INDEX 相关过程", True, "共 %d 个" % len(rows)))

            print("\n== 2. 过程签名（参数名/类型/顺序）==")
            params = show(
                cur,
                "information_schema.parameters",
                "SELECT specific_schema, specific_name, ordinal_position, parameter_mode, "
                "       parameter_name, data_type "
                "FROM information_schema.parameters "
                "WHERE specific_name LIKE '%REFRESH%' ORDER BY specific_schema, specific_name, ordinal_position",
            )

            print("\n== 3. 库里所有 dbms_ 前缀的包 ==")
            show(
                cur,
                "所有 dbms_ 包",
                "SELECT DISTINCT routine_schema FROM information_schema.routines "
                "WHERE routine_schema LIKE '%dbms%' ORDER BY 1",
            )

            print("\n== 4. SHOW CREATE PROCEDURE ==")
            show(cur, "SHOW CREATE PROCEDURE dbms_index_manager.REFRESH",
                 "SHOW CREATE PROCEDURE dbms_index_manager.REFRESH")

            print("\n== 5. 试探调用形式 ==")
            attempts = [
                ("无参数（基线）", "CALL dbms_index_manager.REFRESH()"),
                ("一个参数：表名", "CALL dbms_index_manager.REFRESH('products')"),
                ("一个参数：库名", "CALL dbms_index_manager.REFRESH('shop')"),
                ("两个参数：库+表", "CALL dbms_index_manager.REFRESH('shop','products')"),
                ("两个参数：表+索引", "CALL dbms_index_manager.REFRESH('products','idx_products_vec')"),
                ("三个参数：库+表+索引",
                 "CALL dbms_index_manager.REFRESH('shop','products','idx_products_vec')"),
            ]
            for label, sql in attempts:
                try:
                    cur.execute(sql)
                    print("  [OK]   %-28s 调用成功" % label)
                    findings.append((label, True, "调用成功"))
                except Exception as exc:  # noqa: BLE001
                    msg = str(exc)[:120]
                    print("  [FAIL] %-28s %s" % (label, msg))
                    findings.append((label, False, msg))

            print("\n== 6. 是否有查看索引进度/状态的视图 ==")
            show(
                cur,
                "information_schema 里与 vector/index 相关的表",
                "SELECT table_schema, table_name FROM information_schema.tables "
                "WHERE table_name LIKE '%INDEX%' OR table_name LIKE '%VECTOR%' "
                "ORDER BY table_schema, table_name",
            )

    out = REPO / "docs" / "报告素材" / "M1-M3-index-latency"
    out.mkdir(parents=True, exist_ok=True)
    lines = [
        "# M3：dbms_index_manager 接口探测",
        "",
        "- 脚本：`scripts/probe_m3_refresh_api.py`，数据库副本；只读查询 + 试探调用",
        "",
        "| 尝试 | 结果 | 说明 |",
        "| --- | --- | --- |",
    ]
    for label, ok, detail in findings:
        lines.append("| %s | %s | %s |" % (label, "成功" if ok else "失败", detail.replace("|", "/")))
    lines.append("")
    if params is not None:
        lines += ["## REFRESH 的参数签名（来自 information_schema.parameters）", ""]
        if params:
            lines += ["| schema | 过程 | 序号 | 模式 | 参数名 | 类型 |", "| --- | --- | --- | --- | --- | --- |"]
            for r in params:
                lines.append("| %s | %s | %s | %s | %s | %s |" % tuple(str(x) for x in r[:6]))
        else:
            lines.append("（空 —— 说明该系统过程没有声明参数）")
        lines.append("")
    (out / "m3-api.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n证据写入：", out / "m3-api.md")
    cleanup(TMP)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
