"""兼容补丁：指导书实验3 步骤06 与 07/08 的字段名不一致（06 写 `text`，07/08 读 `query_text`）。

本脚本不改动任何教学代码，只在 06 产出 JSON 之后补一个 `query_text` 别名，
使 07_error_analysis.py / 08_keyword_vs_semantic.py 能按指导书原样运行。
"""

import json
from pathlib import Path

p = Path("./output/paraphrase_query_evaluation.json")
d = json.loads(p.read_text(encoding="utf-8"))
patched = 0
for row in d.get("per_query_results", []):
    if "query_text" not in row and "text" in row:
        row["query_text"] = row["text"]
        patched += 1
p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
print("patched rows:", patched, "->", p)
