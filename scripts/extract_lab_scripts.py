"""从实验指导书 docx 中抽取代码清单，还原成可运行的 .py 文件。

用法: python extract_lab_scripts.py
输出: F:\\db-lab\\labs\\lab0\\*.py 与 F:\\db-lab\\labs\\lab3\\*.py
"""

import re
import sys
from pathlib import Path

import docx

BASE = Path(r"F:\db-lab")
DOCS = BASE / "docs"

# 表格序号 -> 文件名（序号为文档中表格出现顺序，从 1 开始）
LAB0_MAP = {
    23: "00_check_env.py",
    25: "01_seekdb_basics.py",
}

LAB3_MAP = {
    11: "00_check_env.py",
    13: "01_semantic_similarity_demo.py",
    15: "02_prepare_semantic_dataset.py",
    17: "03_build_semantic_seekdb.py",
    19: "04_single_semantic_query.py",
    21: "05_evaluate_semantic_retrieval.py",
    23: "06_paraphrase_query_test.py",
    25: "07_error_analysis.py",
    27: "08_keyword_vs_semantic.py",
    29: "09_final_summary.py",
}


def table_text(table) -> str:
    cells = table._cells
    return cells[0].text if cells else ""


def extract(docx_path: Path, mapping: dict, out_dir: Path) -> None:
    doc = docx.Document(str(docx_path))
    tables = doc.tables
    out_dir.mkdir(parents=True, exist_ok=True)
    print("doc: %s (%d tables)" % (docx_path.name, len(tables)))
    for idx, name in sorted(mapping.items()):
        if idx > len(tables):
            print("  !! table %d missing" % idx)
            continue
        code = table_text(tables[idx - 1])
        # 清理：去掉零宽字符与行尾空白
        code = code.replace("\u200b", "").replace("\xa0", " ")
        lines = [ln.rstrip() for ln in code.splitlines()]
        # 去掉首尾空行
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        text = "\n".join(lines) + "\n"
        target = out_dir / name
        target.write_text(text, encoding="utf-8")
        first = lines[0][:80] if lines else ""
        print("  -> %-38s %4d lines | %s" % (name, len(lines), first))


def main() -> int:
    extract(DOCS / "SeekDB_实验0_环境配置与向量入门.docx", LAB0_MAP, BASE / "labs" / "lab0")
    extract(DOCS / "SeekDB_实验3_语义查询.docx", LAB3_MAP, BASE / "labs" / "lab3")
    return 0


if __name__ == "__main__":
    sys.exit(main())
