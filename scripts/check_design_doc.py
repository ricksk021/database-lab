"""检查 docs/数据库设计.md：表格列数一致性、mermaid 块配对、文件引用是否存在。"""

import re
from pathlib import Path

REPO = Path(r"F:\db-lab")
DOC = REPO / "docs" / "数据库设计.md"  # docs 不随仓库分发

if not DOC.exists():
    print("docs/数据库设计.md 不存在（docs 不随仓库分发，仅本地保留），跳过检查。")
    raise SystemExit(0)
lines = DOC.read_text(encoding="utf-8").splitlines()

problems = []
# 1) 表格列数
i = 0
while i < len(lines):
    if lines[i].strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s\-:|]+\|\s*$", lines[i + 1]):
        header = lines[i].count("|")
        j = i + 2
        while j < len(lines) and lines[j].strip().startswith("|"):
            if lines[j].count("|") != header:
                problems.append("表格列数不一致 行%d（期望%d 实际%d）: %s" % (j + 1, header, lines[j].count("|"), lines[j][:60]))
            j += 1
        i = j
    else:
        i += 1

# 2) mermaid 代码块配对
in_mermaid = False
mermaid_lines = []
for k, line in enumerate(lines, 1):
    if line.strip().startswith("```mermaid"):
        in_mermaid = True
        mermaid_lines = []
        continue
    if in_mermaid and line.strip() == "```":
        in_mermaid = False
        continue
    if in_mermaid:
        mermaid_lines.append((k, line))
if in_mermaid:
    problems.append("mermaid 代码块未闭合")

# 3) mermaid 关系行格式检查（ENTITY ||--o{ ENTITY : "label" 或 ENTITY ||--|{ ENTITY : "label"）
rel_re = re.compile(r'^\s*[A-Z_]+\s+\|\|--(?:o\{|\|\{)\s+[A-Z_]+\s*:\s*".*"\s*$')
bad_rel = [
    (k, l)
    for k, l in mermaid_lines
    if l.strip() and not l.strip().startswith("erDiagram") and not rel_re.match(l)
]
for k, l in bad_rel:
    problems.append("mermaid 关系行格式可疑 行%d: %s" % (k, l.strip()))

# 4) 引用的仓库内文件是否存在
refs = set(re.findall(r"`((?:sql|scripts|docs|app)/[^`]+)`", DOC.read_text(encoding="utf-8")))
missing = [r for r in sorted(refs) if not (REPO / r).exists()]

print("行数:", len(lines))
print("表格列数不一致:", sum(1 for p in problems if p.startswith("表格")))
print("mermaid 关系行数:", len([1 for k, l in mermaid_lines if l.strip()]))
print("引用文件数:", len(refs), "缺失:", missing)
print("其他问题:")
for p in problems:
    print("  -", p)
