"""F4：SQL 查询台的预设查询（白名单）。

安全边界：
  - 页面只接受**预设编号**，不接受任何自由 SQL 文本（与设计文档 F19 一致）；
  - 解析时校验语句必须以 SELECT/WITH 开头，非只读语句直接拒绝执行；
  - 结果行数截断到 200 行，避免一条查询把浏览器拖死。
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from . import db
from .services import BusinessError

QUERY_FILE = Path(__file__).resolve().parents[1] / "sql" / "03_queries.sql"
MAX_ROWS = 200
_MARKER = re.compile(r"^-- @q (\S+)\s+(.*)$")
_cache: list[dict] | None = None


def load_presets() -> list[dict]:
    """解析 sql/03_queries.sql，返回 [{id, title, sql, readonly}]。"""
    global _cache
    if _cache is not None:
        return _cache
    if not QUERY_FILE.exists():
        raise BusinessError("找不到预设查询文件：%s" % QUERY_FILE)
    presets: list[dict] = []
    current: dict | None = None
    for line in QUERY_FILE.read_text(encoding="utf-8").splitlines():
        match = _MARKER.match(line)
        if match:
            if current is not None:
                presets.append(current)
            current = {"id": match.group(1), "title": match.group(2).strip(), "lines": []}
            continue
        if current is None or line.strip().startswith("--"):
            continue  # 注释不进入 SQL（其中可能出现 %s 等字样，避免误当占位符）
        current["lines"].append(line)
    if current is not None:
        presets.append(current)

    for preset in presets:
        sql = "\n".join(preset.pop("lines")).strip().rstrip(";").strip()
        head = sql.split(None, 1)[0].upper() if sql else ""
        preset["sql"] = sql
        preset["readonly"] = head in ("SELECT", "WITH")
    _cache = presets
    return presets


def run_preset(query_id: str, *, max_rows: int = MAX_ROWS) -> dict:
    """执行指定编号的预设查询（只读），返回列名、行与耗时。"""
    preset = next((p for p in load_presets() if p["id"] == query_id), None)
    if preset is None:
        raise BusinessError("查询编号不存在：%s" % query_id)
    if not preset["readonly"]:
        raise BusinessError("该预设不是只读查询，已拒绝执行")

    started = time.perf_counter()
    with db.connect(db.current_db()) as conn:
        with conn.cursor() as cur:
            cur.execute(preset["sql"])
            columns = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall() if cur.description else []
    elapsed = round((time.perf_counter() - started) * 1000, 1)
    truncated = len(rows) > max_rows
    return {
        "id": preset["id"],
        "title": preset["title"],
        "sql": preset["sql"],
        "columns": columns,
        "rows": [list(r) for r in rows[:max_rows]],
        "total_rows": len(rows),
        "truncated": truncated,
        "elapsed_ms": elapsed,
    }
