"""M1（第 3 版）：单行 UPDATE 后，新/旧向量在索引里的可见性时间线。

前两版为什么无效：
  v1：旧/新两段"垃圾句"结构雷同，embedding 太近 → 新标记也能命中；
  v2：用固定阈值 0.5 判断"可见"，但 BGE-small 对相关文本的距离本来就在 0.8 左右
      → 基线被判成"旧不可见"。同一次运行里 ANN 距离与精确距离完全一致，
      说明索引本身没问题，是判据错了。

v3 的做法：**阈值每轮现场校准**，不依赖任何先验常数。
  - 每轮先写入旧描述并 REFRESH，分别算出"旧文本的精确距离 e_old"与"新文本的精确距离 e_new"；
  - 断言两者至少相差 0.3（否则语义区分度不够，该轮作废）；
  - 阈值 th = (e_old + e_new) / 2，之后"ANN 距离 < th"即认为该文本的向量在索引里。
  - 这同时给了每轮一个"这个商品到底在不在索引里"的清晰判据：
    不在 ANN 结果里 = 索引里暂时没有这个向量（既不是新也不是旧）。

回答：
  ① 新向量多久能被 ANN 检索到；
  ② 期间旧向量是否还被检索到（残留风险）；
  ③ 是否出现"两条都不可见"的空窗（索引里暂时没有这个商品）。
"""

from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from probe_common import cleanup, prepare_copy  # noqa: E402

TMP = prepare_copy("m1_visibility.db")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.embedding import encode_passages, encode_query  # noqa: E402

ROUNDS = 5
POLL_INTERVAL = 0.2
MAX_WAIT = 10.0
ANN_K = 50
MIN_SEPARATION = 0.3

# 短、关键词密集、语义完全无关的两段文本
OLD_TEXT = "潜艇夜潜检修照明灯，耐压防水"
NEW_TEXT = "天文望远镜太阳滤光罩，抗眩光耐高温"


def ann_distance(cur, query: str, pid: int) -> float | None:
    q = db.vector_literal(encode_query(query))
    cur.execute(
        "SELECT p.id, l2_distance(p.embedding, %s) AS d FROM products p "
        "WHERE p.status='on_sale' AND p.stock>0 ORDER BY d APPROXIMATE LIMIT %d" % (q, ANN_K)
    )
    for row in cur.fetchall():
        if row[0] == pid:
            return float(row[1])
    return None


def exact_distance(cur, text: str, pid: int) -> float:
    """用**query 编码**（带检索指令）算精确距离——必须与 ANN 查询用同一种编码，
    否则拿 passage 编码的距离去和 query 编码的 ANN 距离比，阈值就失去意义（v3 初稿踩过）。"""
    v = db.vector_literal(encode_query(text))
    cur.execute("SELECT l2_distance(embedding, %s) FROM products WHERE id=%s", (v, pid))
    return float(cur.fetchone()[0])


def write_product(cur, pid: int, name: str, text: str) -> None:
    v = db.vector_literal(encode_passages([name + "。" + text])[0])
    cur.execute("UPDATE products SET description=%s, embedding=%s WHERE id=%s", (text, v, pid))


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    rows = []
    design_ok = True
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM products")
            n_products = cur.fetchone()[0]
            cur.execute("SELECT id, name FROM products WHERE status='on_sale' AND stock>0 ORDER BY id LIMIT 1")
            pid, pname = cur.fetchone()
            cur.execute("SELECT VERSION()")
            version = cur.fetchone()[0]
            print("商品 %d 条；测试商品 id=%s %s；引擎 %s" % (n_products, pid, pname, version))

            for i in range(1, ROUNDS + 1):
                # ---- 基线：旧文本 + REFRESH ----
                t0 = time.perf_counter()
                write_product(cur, pid, pname, OLD_TEXT)
                cur.execute("CALL dbms_index_manager.REFRESH()")
                refresh_s = time.perf_counter() - t0

                e_old = exact_distance(cur, OLD_TEXT, pid)
                e_new = exact_distance(cur, NEW_TEXT, pid)
                gap = e_new - e_old
                if gap < MIN_SEPARATION:
                    print("  [第 %d 轮] 两段文本区分度不足（e_old=%.3f e_new=%.3f）——作废"
                          % (i, e_old, e_new))
                    design_ok = False
                    continue
                th = (e_old + e_new) / 2

                a_old = ann_distance(cur, OLD_TEXT, pid)
                a_new = ann_distance(cur, NEW_TEXT, pid)
                if not (a_old is not None and a_old < th and (a_new is None or a_new >= th)):
                    print("  [第 %d 轮] 基线不成立：旧 ANN=%s 新 ANN=%s 阈值=%.3f ——作废"
                          % (i, a_old, a_new, th))
                    design_ok = False
                    continue

                # ---- 切换成新文本（不刷新），轮询 ----
                write_product(cur, pid, pname, NEW_TEXT)
                start = time.perf_counter()
                t_new = t_old_gone = t_blank_start = None
                blank_until = None
                while time.perf_counter() - start < MAX_WAIT:
                    a_n = ann_distance(cur, NEW_TEXT, pid)
                    a_o = ann_distance(cur, OLD_TEXT, pid)
                    elapsed = time.perf_counter() - start
                    new_vis = a_n is not None and a_n < th
                    old_vis = a_o is not None and a_o < th
                    if not new_vis and not old_vis and t_blank_start is None:
                        t_blank_start = elapsed
                    if new_vis and t_blank_start is not None and blank_until is None:
                        blank_until = elapsed
                    if new_vis and t_new is None:
                        t_new = elapsed
                    if not old_vis and t_old_gone is None:
                        t_old_gone = elapsed
                    if t_new is not None and t_old_gone is not None:
                        break
                    time.sleep(POLL_INTERVAL)

                rows.append({
                    "round": i, "t_new": t_new, "t_old_gone": t_old_gone,
                    "blank": (blank_until - t_blank_start) if (t_blank_start is not None and blank_until) else None,
                    "refresh_s": refresh_s, "th": th,
                    "e_old": e_old, "e_new": e_new,
                })
                print("  [第 %d 轮] 新可见 %-6s | 旧消失 %-6s | 空窗 %-6s | 阈值 %.3f | 刷新 %.2fs"
                      % (i,
                         ("%.2fs" % t_new) if t_new is not None else ">10s",
                         ("%.2fs" % t_old_gone) if t_old_gone is not None else ">10s",
                         ("%.2fs" % (blank_until - t_blank_start)) if (t_blank_start is not None and blank_until) else "无",
                         th, refresh_s))

    print("\n==== M1 汇总 ====")
    if not design_ok or not rows:
        print("测试设计无效，不产出结论")
        cleanup(TMP)
        return 2
    news = [r["t_new"] if r["t_new"] is not None else MAX_WAIT for r in rows]
    olds = [r["t_old_gone"] if r["t_old_gone"] is not None else MAX_WAIT for r in rows]
    med_new, med_old = statistics.median(news), statistics.median(olds)
    med_refresh = statistics.median([r["refresh_s"] for r in rows])
    print("新向量可见：中位数 %.2fs，逐轮 %s" % (med_new, ["%.2f" % v for v in news]))
    print("旧向量消失：中位数 %.2fs，逐轮 %s" % (med_old, ["%.2f" % v for v in olds]))
    print("基线 REFRESH：中位数 %.2fs" % med_refresh)

    out = REPO / "docs" / "报告素材" / "M1-M3-index-latency"
    out.mkdir(parents=True, exist_ok=True)
    lines = [
        "# M1：单行更新后的检索可见性（第 3 版，阈值自校准）",
        "",
        "- 脚本：`scripts/probe_m1_visibility.py`；数据库副本；商品 %d 条；引擎 %s" % (n_products, version),
        "- 判据：每轮用两条文本的**精确距离**取中点作为阈值，ANN 距离小于阈值即『该向量在索引里』",
        "- 轮询 200ms，最长 10s；Query 用 BGE 加指令编码（与线上检索一致）",
        "",
        "| 轮次 | 阈值 | 新向量可见 | 旧向量消失 | 空窗 | 基线 REFRESH |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append(
            "| %d | %.3f | %s | %s | %s | %.2fs |"
            % (r["round"], r["th"],
               ("%.2fs" % r["t_new"]) if r["t_new"] is not None else ">10s",
               ("%.2fs" % r["t_old_gone"]) if r["t_old_gone"] is not None else ">10s",
               ("%.2fs" % r["blank"]) if r["blank"] is not None else "无",
               r["refresh_s"])
        )
    lines += [
        "",
        "**中位数：新向量可见 %.2fs；旧向量消失 %.2fs；REFRESH %.2fs。**" % (med_new, med_old, med_refresh),
        "",
        "> 说明：本实验测的是**单行 UPDATE**（换描述并换向量）；"
        "与此前测过的『批量 INSERT 后约 1s 可见』不是同一场景。",
        "",
    ]
    (out / "m1-visibility.md").write_text("\n".join(lines), encoding="utf-8")
    print("证据写入：", out / "m1-visibility.md")
    cleanup(TMP)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
