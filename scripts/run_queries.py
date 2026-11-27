"""执行 sql/03_queries.sql 里的全部查询，产出可复用的证据文件。

为什么需要这个脚本：
  1) 查询集是报告交付物，必须证明"每条都能跑通、有真实结果"，而不是只写在文档里；
  2) 结果会被页面与测试复用，脚本化执行可以随时回归；
  3) 输出 markdown 直接进 docs/报告素材/B3-queries/，报告写作时不用重新跑。

用法：~/seekdb-labs/app/.venv/bin/python /mnt/f/db-lab/scripts/run_queries.py
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

from app import db  # noqa: E402
from app.config import settings  # noqa: E402

QUERIES_FILE = REPO / "sql" / "03_queries.sql"
OUT_DIR = REPO / "docs" / "报告素材" / "B3-queries"
MAX_ROWS = 8


def parse_queries(text: str) -> list[dict]:
    """按 `-- @q <编号> <说明>` 切分查询。"""
    items: list[dict] = []
    current = None
    for line in text.splitlines():
        m = re.match(r"^--\s*@q\s+(\S+)\s+(.*)$", line)
        if m:
            current = {"id": m.group(1), "title": m.group(2).strip(), "lines": []}
            items.append(current)
            continue
        if current is not None:
            current["lines"].append(line)
    for it in items:
        sql = "\n".join(it["lines"])
        # 去掉注释行与空尾，补回分号
        sql = "\n".join(ln for ln in sql.splitlines() if not ln.strip().startswith("--")).strip()
        it["sql"] = sql.rstrip(";").strip()
    return items


def fmt_cell(value, width: int = 40) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, float):
        text = "%.4f" % value
    else:
        text = str(value)
    text = text.replace("|", "/").replace("\n", " ")
    return text if len(text) <= width else text[: width - 1] + "…"


def main() -> int:
    queries = parse_queries(QUERIES_FILE.read_text(encoding="utf-8"))
    print("解析到 %d 条查询" % len(queries))
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    db.start(settings.data_dir, settings.db_name)
    md = [
        "# B3 关键业务查询：执行结果",
        "",
        "- 脚本：`scripts/run_queries.py`，数据源：`sql/03_queries.sql`",
        "- 数据库：应用库 `shop`（200 商品 / 65 单据 / 321 流水）",
        "- 说明：每条查询最多展示前 %d 行，完整结果可由同一脚本复现。" % MAX_ROWS,
        "",
        "## 汇总",
        "",
        "| 编号 | 说明 | 返回行数 | 耗时(ms) | 结果 |",
        "| --- | --- | --- | --- | --- |",
    ]
    body: list[str] = []
    ok = 0

    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            for q in queries:
                t0 = time.perf_counter()
                try:
                    cur.execute(q["sql"])
                    rows = cur.fetchall()
                    cols = [d[0] for d in cur.description] if cur.description else []
                    ms = (time.perf_counter() - t0) * 1000
                    ok += 1
                    status = "PASS"
                except Exception as exc:  # noqa: BLE001
                    rows, cols = [], []
                    ms = (time.perf_counter() - t0) * 1000
                    status = "FAIL: %s" % str(exc)[:120]
                print("  %-4s %-40s rows=%-4d %.1fms %s" % (q["id"], q["title"][:38], len(rows), ms, status))
                md.append(
                    "| %s | %s | %d | %.1f | %s |"
                    % (q["id"], q["title"], len(rows), ms, "PASS" if status == "PASS" else status)
                )

                body += ["", "## %s %s" % (q["id"], q["title"]), "", "```sql", q["sql"].strip() + ";", "```", ""]
                if status != "PASS":
                    body += ["> 执行失败：%s" % status, ""]
                    continue
                if not rows:
                    body.append("> 返回 0 行（Q11 属于预期：说明对账通过）" if q["id"] == "Q11" else "> 返回 0 行")
                    body.append("")
                    continue
                body.append("| # | " + " | ".join(cols) + " |")
                body.append("| --- | " + " | ".join("---" for _ in cols) + " |")
                for i, r in enumerate(rows[:MAX_ROWS], 1):
                    body.append("| %d | " % i + " | ".join(fmt_cell(v) for v in r) + " |")
                if len(rows) > MAX_ROWS:
                    body.append("")
                    body.append("> 共 %d 行，此处仅展示前 %d 行。" % (len(rows), MAX_ROWS))
                body.append("")

    md += body
    out = OUT_DIR / "query-results.md"
    out.write_text("\n".join(md), encoding="utf-8")
    print("\n%d/%d 条查询执行成功" % (ok, len(queries)))
    print("结果写入：", out)
    db.stop()
    return 0 if ok == len(queries) else 1


if __name__ == "__main__":
    raise SystemExit(main())
