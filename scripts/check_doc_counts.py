"""核对设计文档里"行数类"声明是否与实际一致（防止文档写 19 条、表里只有 17 条这种笔误）。"""

import re
from pathlib import Path

DOC = Path(r"F:\db-lab\docs\数据库设计.md")  # docs 不随仓库分发

if not DOC.exists():
    print("docs/数据库设计.md 不存在（docs 不随仓库分发，仅本地保留），跳过检查。")
    raise SystemExit(0)
lines = DOC.read_text(encoding="utf-8").splitlines()


def table_rows_after(header_keyword: str) -> list[str]:
    """找到包含 header_keyword 的表头，返回其数据行。"""
    for i, line in enumerate(lines):
        if header_keyword in line and line.strip().startswith("|"):
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append(lines[j])
                j += 1
            return rows
    return []


checks = [
    ("权限矩阵", "| # | 功能点 |", 19),
    ("联系清单", "| # | 联系 |", 11),
    ("关系模式", "| # | 关系模式 |", 11),
    ("异常清单", "| 异常 | 触发场景 |", 14),
]

ok = True
for label, key, expected in checks:
    rows = table_rows_after(key)
    flag = "OK" if len(rows) == expected else "MISMATCH"
    if len(rows) != expected:
        ok = False
    print("%-8s %-12s 期望 %2d 行，实际 %2d 行 -> %s" % (label, "", expected, len(rows), flag))

# 功能点编号必须连续 F01..F19
fids = []
for row in table_rows_after("| # | 功能点 |"):
    m = re.match(r"\|\s*(F\d{2})\s*\|", row)
    if m:
        fids.append(m.group(1))
expected_ids = ["F%02d" % i for i in range(1, 20)]
print("功能点编号:", "连续" if fids == expected_ids else "不连续 -> %s" % fids)

# mermaid 行数
mm = [l for l in lines if l.strip().startswith("```mermaid")]
print("mermaid 块数:", len(mm))

print("\n总体:", "一致" if ok and fids == expected_ids else "存在不一致")
