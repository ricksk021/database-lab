"""M1b：隔离"UPDATE 向量后，索引到底有没有更新"。

背景：M1 基线连续 5 轮都拿到完全相同的 ANN 距离（0.8859 / 1.1754），
      即便每次都调用了 CALL dbms_index_manager.REFRESH()。这有两种可能：
        (a) 存储的 embedding 没被更新（应用层问题）；
        (b) 存储更新了，但向量索引没跟着更新（引擎语义/限制）。
本脚本用"精确距离 vs ANN 距离"对照把两者分开，并验证三个动作：
  1) INSERT 新行 → ANN 是否可见（对照组）
  2) UPDATE embedding → 存储是否变、ANN 是否变（REFRESH 前后各测一次）
  3) DELETE + INSERT（同 id）→ ANN 是否可见（绕行方案）
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from probe_common import cleanup, prepare_copy  # noqa: E402

TMP = prepare_copy("m1b_index_update.db")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.embedding import encode_passages, encode_query  # noqa: E402

ANN_K = 200  # 全表都取回来，确保"找不到"不是因为 K 太小
VISIBLE = 0.5

Q = "潜艇水下检修照明"  # 查询意图
TEXT_OLD = "鲸落牌深潜夜航灯，用于潜艇水下检修照明，耐压防水。"
TEXT_NEW = "星尘牌天文滤光罩，用于望远镜观测太阳，抗眩光耐高温。"


def vec_passage(text: str) -> str:
    return db.vector_literal(encode_passages([text])[0])


def vec_query() -> str:
    return db.vector_literal(encode_query(Q))


def exact_distance(cur, pid: int, qvec: str) -> float:
    cur.execute("SELECT l2_distance(embedding, %s) FROM products WHERE id=%s", (qvec, pid))
    row = cur.fetchone()
    return float(row[0]) if row else -1.0


def ann_distance(cur, qvec: str, pid: int) -> float | None:
    cur.execute(
        "SELECT p.id, l2_distance(p.embedding, %s) AS d FROM products p ORDER BY d APPROXIMATE LIMIT %d"
        % (qvec, ANN_K)
    )
    for row in cur.fetchall():
        if row[0] == pid:
            return float(row[1])
    return None


def line(label: str, exact: float, ann: float | None) -> None:
    print("   %-28s 精确距离=%.4f  ANN距离=%s"
          % (label, exact, ("%.4f" % ann) if ann is not None else "（不在 ANN 结果里）"))


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    qvec = vec_query()
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM products")
            print("商品数：", cur.fetchone()[0])

            print("\n== 1) 对照组：INSERT 新行，ANN 是否可见 ==")
            cur.execute(
                "INSERT INTO products (sku, name, description, category_id, price, stock, safety_stock, "
                "status, embedding) VALUES ('PROBE-INS','探针插入商品',%s,1,1.00,5,1,'on_sale',%s)",
                (TEXT_OLD, vec_passage(TEXT_OLD)),
            )
            ins_id = cur.lastrowid
            e = exact_distance(cur, ins_id, qvec)
            a = ann_distance(cur, qvec, ins_id)
            line("插入后（未刷新）", e, a)
            cur.execute("CALL dbms_index_manager.REFRESH()")
            e = exact_distance(cur, ins_id, qvec)
            a = ann_distance(cur, qvec, ins_id)
            line("插入后（REFRESH）", e, a)

            print("\n== 2) UPDATE embedding：存储 vs ANN ==")
            cur.execute(
                "UPDATE products SET description=%s, embedding=%s WHERE id=%s",
                (TEXT_NEW, vec_passage(TEXT_NEW), ins_id),
            )
            e = exact_distance(cur, ins_id, qvec)
            a = ann_distance(cur, qvec, ins_id)
            line("UPDATE 后（未刷新）", e, a)

            cur.execute("CALL dbms_index_manager.REFRESH()")
            e = exact_distance(cur, ins_id, qvec)
            a = ann_distance(cur, qvec, ins_id)
            line("UPDATE 后（REFRESH）", e, a)

            for wait in (1, 3):
                time.sleep(wait)
                e = exact_distance(cur, ins_id, qvec)
                a = ann_distance(cur, qvec, ins_id)
                line("UPDATE 后（再等 %ds）" % wait, e, a)

            print("\n== 3) 绕行方案：DELETE + INSERT（同 id）==")
            cur.execute(
                "DELETE FROM products WHERE id=%s", (ins_id,)
            )
            cur.execute(
                "INSERT INTO products (id, sku, name, description, category_id, price, stock, "
                "safety_stock, status, embedding) VALUES (%s,'PROBE-INS2','探针插入商品2',%s,1,1.00,5,1,'on_sale',%s)",
                (ins_id, TEXT_NEW, vec_passage(TEXT_NEW)),
            )
            e = exact_distance(cur, ins_id, qvec)
            a = ann_distance(cur, qvec, ins_id)
            line("重插后（未刷新）", e, a)
            cur.execute("CALL dbms_index_manager.REFRESH()")
            e = exact_distance(cur, ins_id, qvec)
            a = ann_distance(cur, qvec, ins_id)
            line("重插后（REFRESH）", e, a)

            print("\n== 4) 对照：直接插入一条新行（内容与 TEXT_NEW 相同）==")
            cur.execute(
                "INSERT INTO products (sku, name, description, category_id, price, stock, safety_stock, "
                "status, embedding) VALUES ('PROBE-INS3','探针插入商品3',%s,1,1.00,5,1,'on_sale',%s)",
                (TEXT_NEW, vec_passage(TEXT_NEW)),
            )
            ins3 = cur.lastrowid
            e = exact_distance(cur, ins3, qvec)
            a = ann_distance(cur, qvec, ins3)
            line("新插入（未刷新）", e, a)
            cur.execute("CALL dbms_index_manager.REFRESH()")
            e = exact_distance(cur, ins3, qvec)
            a = ann_distance(cur, qvec, ins3)
            line("新插入（REFRESH）", e, a)

            print("\n判读方法：")
            print("  精确距离小、ANN 距离大  → 存储已更新，索引没跟上（引擎语义问题）")
            print("  精确距离与 ANN 都小    → 索引已更新")
            print("  精确距离与 ANN 都大    → 存储没更新（应用层问题）")

    cleanup(TMP)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
