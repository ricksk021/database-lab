"""A7：从库内元数据自动生成数据字典。

为什么不手写：
  1) 11 张表 90 多个字段，手抄必然与 DDL 漂移；
  2) 老师可能现场核对字段类型/约束，字典与库不一致是最容易翻车的地方；
  3) 后续每次改表，重跑本脚本即可同步。

数据来源：`SHOW FULL COLUMNS`（列、类型、可空、默认值、键、注释）
          + `information_schema.statistics`（索引）
          + `information_schema.key_column_usage`（外键）
输出：docs/数据字典.md
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

from app import db  # noqa: E402
from app.config import settings  # noqa: E402

OUT = REPO / "docs" / "数据字典.md"

# 表的中文说明（表注释里也有，这里补充"这张表为什么存在"）
TABLE_PURPOSE = {
    "roles": "三种业务角色的定义（权限矩阵的落点）",
    "users": "登录主体；口令以 scrypt 散列存储，归属一个角色",
    "categories": "商品分类（12 个类目）",
    "suppliers": "供应商主数据；被单据引用时不允许删除",
    "products": "商品主表，含语义向量（embedding）与受控冗余的当前库存（stock）",
    "product_suppliers": "商品×供应商的 M:N 供货关系，带供货价、起订量、供货周期",
    "stock_in_orders": "入库单（采购入库 / 退货入库），含状态机与来源单据引用",
    "stock_in_items": "入库明细（弱实体，随单据级联删除）",
    "stock_out_orders": "出库单（销售出库 / 领料出库）",
    "stock_out_items": "出库明细（弱实体，随单据级联删除）",
    "stock_movements": "库存流水，库存变动的唯一真相（不可变）",
}

ORDER = list(TABLE_PURPOSE.keys())


def esc(value) -> str:
    if value is None:
        return "—"
    text = str(value).replace("|", "/").replace("\n", " ")
    return text


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    lines = [
        "# 数据字典",
        "",
        "> 自动生成，请勿手改：`~/seekdb-labs/app/.venv/bin/python /mnt/f/db-lab/scripts/gen_data_dictionary.py`",
        "> 生成时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "> 对应 DDL：`sql/01_schema.sql`；对应库：`shop`（seekdb 1.4.0.post1）",
        "",
        "## 0. 表清单",
        "",
        "| # | 表名 | 说明 | 字段数 | 主键 | 外键数 | 索引数 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]

    summary = []
    detail_blocks: list[str] = []

    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name, table_type, table_comment FROM information_schema.tables "
                "WHERE table_schema = %s",
                (settings.db_name,),
            )
            tables = {r[0]: (r[1], r[2]) for r in cur.fetchall()}

            for idx, table in enumerate(ORDER, 1):
                if tables.get(table, ("", ""))[0] != "BASE TABLE":
                    print("!! 表不存在或不是基表：", table)
                    continue
                comment = tables[table][1] or ""

                cur.execute("SHOW FULL COLUMNS FROM %s" % table)
                cols = cur.fetchall()  # Field, Type, Collation, Null, Key, Default, Extra, Privileges, Comment

                # 索引必须用 SHOW INDEX：information_schema.statistics 会把向量索引的
                # 内部隐藏索引（__pk_increment / __type_* / *_snapshot_data_table）也列出来，
                # 且列名显示为内部列名，不适合写进数据字典。
                cur.execute("SHOW INDEX FROM %s" % table)
                idx_rows = cur.fetchall()  # Table, Non_unique, Key_name, Seq_in_index, Column_name, ..., Index_type
                idx_map: dict[str, dict] = {}
                for r in idx_rows:
                    name, non_unique, seq, col, itype = r[2], r[1], r[3], r[4], r[10]
                    e = idx_map.setdefault(name, {"unique": non_unique == 0, "cols": [], "type": itype})
                    e["cols"].append((seq, col))
                for e in idx_map.values():
                    e["cols"] = [c for _, c in sorted(e["cols"])]

                cur.execute(
                    "SELECT constraint_name, column_name, referenced_table_name, referenced_column_name "
                    "FROM information_schema.key_column_usage "
                    "WHERE table_schema=%s AND table_name=%s AND referenced_table_name IS NOT NULL "
                    "ORDER BY constraint_name, ordinal_position",
                    (settings.db_name, table),
                )
                fk_rows = cur.fetchall()

                pk = [c[0] for c in cols if c[4] == "PRI"]
                lines.append(
                    "| %d | `%s` | %s | %d | %s | %d | %d |"
                    % (idx, table, comment or TABLE_PURPOSE.get(table, ""), len(cols),
                       "、".join(pk) or "—", len(fk_rows), len(idx_map))
                )
                summary.append((table, len(cols), pk, len(fk_rows), len(idx_map)))

                block = ["", "## %d. `%s` — %s" % (idx, table, TABLE_PURPOSE.get(table, comment)), ""]
                block.append("表注释：%s" % (comment or "—"))
                block.append("")
                block.append("### 字段")
                block.append("")
                block.append("| # | 字段 | 类型 | 可空 | 键 | 默认值 | 附加 | 含义 |")
                block.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
                for i, c in enumerate(cols, 1):
                    field, ctype, _coll, nullable, key, default, extra, _priv, col_comment = c
                    block.append(
                        "| %d | `%s` | %s | %s | %s | %s | %s | %s |"
                        % (i, field, ctype, "是" if nullable == "YES" else "否", key or "—",
                           esc(default), esc(extra), esc(col_comment))
                    )
                block.append("")
                block.append("### 索引")
                block.append("")
                block.append("| 索引名 | 唯一 | 类型 | 列 |")
                block.append("| --- | --- | --- | --- |")
                for name, info in idx_map.items():
                    block.append(
                        "| `%s` | %s | %s | %s |"
                        % (name, "是" if info["unique"] else "否", info["type"], "、".join(info["cols"]))
                    )
                block.append("")
                if fk_rows:
                    block.append("### 外键")
                    block.append("")
                    block.append("| 约束名 | 本表列 | 引用表.列 |")
                    block.append("| --- | --- | --- |")
                    for cname, col, rtab, rcol in fk_rows:
                        block.append("| `%s` | `%s` | `%s`.`%s` |" % (cname, col, rtab, rcol))
                    block.append("")
                detail_blocks.append("\n".join(block))

    lines += [b for b in detail_blocks]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")

    total_cols = sum(s[1] for s in summary)
    print("生成 %d 张表、%d 个字段 -> %s" % (len(summary), total_cols, OUT))
    for table, ncol, pk, nfk, nidx in summary:
        print("  %-20s 字段%2d 主键%-8s 外键%d 索引%d" % (table, ncol, ",".join(pk), nfk, nidx))
    db.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
