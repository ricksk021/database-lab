"""D3–D4 验收：出库事务（库存不足整单回滚）与退货冲销。

同样跑在数据库副本上（复制 → 测试 → 删除），不污染演示库。
"""

from __future__ import annotations

import os
import shutil
import sys
import traceback
from datetime import datetime
from pathlib import Path

HOME = Path.home()
REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

SRC_DB = HOME / "seekdb-labs" / "app-data" / "app.db"
TMP_DB = HOME / "seekdb-labs" / "app-data" / "app_test_out.db"

if not SRC_DB.exists():
    print("找不到应用库：", SRC_DB)
    raise SystemExit(2)
if TMP_DB.exists():
    shutil.rmtree(TMP_DB)


def _ignore_special(directory, names):
    skipped = []
    for name in names:
        path = Path(directory) / name
        if name == "run":
            skipped.append(name)
            continue
        try:
            if path.is_socket() or path.is_fifo():
                skipped.append(name)
        except OSError:
            skipped.append(name)
    return skipped


shutil.copytree(SRC_DB, TMP_DB, ignore=_ignore_special)
os.environ["DBLAB_DATA_DIR"] = str(TMP_DB)

from fastapi.testclient import TestClient  # noqa: E402

from app import db, idempotency, services  # noqa: E402

# 这两套测试关注业务规则与事务边界；"防重复提交"由 test_ledger_stats.py 专门验证。
# 这里让令牌校验恒通过，避免每个创建请求都要先 GET 一次表单去抓令牌。
idempotency.consume = lambda token, scope: True  # noqa: ARG005
from app.main import app  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print("   [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))


def login(client: TestClient, username: str, password: str = "Lab@2026"):
    client.cookies.clear()
    return client.post("/login", data={"username": username, "password": password}, follow_redirects=False)


def stock_of(pid: int) -> int:
    return int(db.query_one("SELECT stock FROM products WHERE id=%s", (pid,))[0])


def mv_sum(pid: int) -> int:
    return int(db.query_one("SELECT COALESCE(SUM(qty_delta),0) FROM stock_movements WHERE product_id=%s", (pid,))[0])


def oid_of(resp) -> int:
    loc = resp.headers.get("location", "")
    if "/outbound/" in loc:
        return int(loc.split("/outbound/")[1].split("?")[0])
    raise AssertionError("没有拿到出库单 id，location=%r" % loc)


def main() -> int:  # noqa: C901
    try:
        with TestClient(app) as client:
            login(client, "admin1")
            rows = db.query_all(
                "SELECT id, name, stock FROM products WHERE stock >= 30 AND status='on_sale' ORDER BY id LIMIT 2"
            )
            check("库中存在库存≥30 的商品对（测试前置）", len(rows) == 2, str([(r[0], r[2]) for r in rows]))
            p1, p1_name, p1_stock = rows[0][0], rows[0][1], int(rows[0][2])
            p2, p2_name, p2_stock = rows[1][0], rows[1][1], int(rows[1][2])

            print("== D3.1 创建草稿（不动库存）==")
            r = client.post(
                "/outbound",
                data={"order_type": "sale", "customer_name": "测试客户", "remark": "D3 冒烟",
                      "product_id": [str(p1), "", "", "", ""],
                      "qty": ["2", "", "", "", ""],
                      "unit_price": ["", "", "", "", ""]},
                follow_redirects=False,
            )
            out1 = oid_of(r)
            order = services.get_out_order(out1)
            check("草稿创建成功且状态 draft", order["status"] == "draft")
            check("草稿不扣库存", stock_of(p1) == p1_stock)
            check("单价留空时取商品售价", abs(order["lines"][0]["unit_price"] - float(
                db.query_one("SELECT price FROM products WHERE id=%s", (p1,))[0])) < 0.01)
            check("金额 = 数量 × 单价",
                  abs(order["total_amount"] - order["lines"][0]["unit_price"] * 2) < 0.01)

            print("== D3.2 确认（扣库存 + 写流水）==")
            base_mv = mv_sum(p1)
            r = client.post("/outbound/%d/confirm" % out1, follow_redirects=False)
            check("确认成功", "ok=" in r.headers.get("location", ""), r.headers.get("location", ""))
            check("库存 -2", stock_of(p1) == p1_stock - 2, str(stock_of(p1)))
            check("流水 -2 且类型为 sale_out", mv_sum(p1) == base_mv - 2)
            mv = db.query_one(
                "SELECT movement_type, ref_type, ref_id FROM stock_movements "
                "WHERE product_id=%s ORDER BY id DESC LIMIT 1", (p1,)
            )
            check("流水来源正确", mv[0] == "sale_out" and mv[1] == "stock_out" and mv[2] == out1, str(mv))
            r = client.post("/outbound/%d/confirm" % out1, follow_redirects=False)
            check("重复确认被拒", "error=" in r.headers.get("location", ""))
            check("重复确认未再扣库存", stock_of(p1) == p1_stock - 2)

            print("== D3.3 库存不足 → 整单回滚 ==")
            r = client.post(
                "/outbound",
                data={"order_type": "sale", "customer_name": "超卖测试", "remark": "",
                      "product_id": [str(p1), "", "", "", ""],
                      "qty": [str(p1_stock + 100), "", "", "", ""],
                      "unit_price": ["", "", "", "", ""]},
                follow_redirects=False,
            )
            out_bad = oid_of(r)
            stock_before = stock_of(p1)
            mv_before = mv_sum(p1)
            r = client.post("/outbound/%d/confirm" % out_bad, follow_redirects=False)
            check("超量确认被拒", "error=" in r.headers.get("location", ""),
                  r.headers.get("location", ""))
            check("拒绝后库存不变", stock_of(p1) == stock_before)
            check("拒绝后没有写流水", mv_sum(p1) == mv_before)
            check("单据仍是草稿（可修改/删除）", services.get_out_order(out_bad)["status"] == "draft")

            print("== D3.4 多行：一行够一行不够 → 整单失败 ==")
            r = client.post(
                "/outbound",
                data={"order_type": "sale", "customer_name": "混合测试", "remark": "",
                      "product_id": [str(p2), str(p1), "", "", ""],
                      "qty": ["1", str(p1_stock + 50), "", "", ""],
                      "unit_price": ["", "", "", "", ""]},
                follow_redirects=False,
            )
            out_mix = oid_of(r)
            s2_before, s1_before = stock_of(p2), stock_of(p1)
            mv2_before = mv_sum(p2)
            r = client.post("/outbound/%d/confirm" % out_mix, follow_redirects=False)
            check("混合单确认被拒", "error=" in r.headers.get("location", ""))
            check("充足那一行也没有被扣（整单回滚）",
                  stock_of(p2) == s2_before and mv_sum(p2) == mv2_before)
            check("不足那一行库存不变", stock_of(p1) == s1_before)

            print("== D3.5 作废与删除草稿 ==")
            r = client.post("/outbound/%d/cancel" % out_bad, follow_redirects=False)
            check("草稿可作废", services.get_out_order(out_bad)["status"] == "cancelled")
            r = client.post("/outbound/%d/delete" % out_bad, follow_redirects=False)
            check("已作废不能删除", "error=" in r.headers.get("location", ""))
            r = client.post("/outbound/%d/delete" % out_mix, follow_redirects=False)
            check("草稿可删除", "ok=" in r.headers.get("location", ""))
            check("删除后查不到", services.get_out_order(out_mix) is None)

            print("== D3.6 权限 ==")
            login(client, "view1")
            check("viewer 访问 /outbound → 403", client.get("/outbound", follow_redirects=False).status_code == 403)

            print("== D4.1 可退量 ==")
            login(client, "admin1")
            items = services.returnable_items(out1)
            check("可退量 = 已出量（尚未退过）", items[0]["remaining"] == 2 and items[0]["returned"] == 0,
                  str(items[0]))

            print("== D4.2 创建退货草稿（不动库存）==")
            stock_before_ret = stock_of(p1)
            r = client.post(
                "/inbound/return",
                data={"source_out_order_id": str(out1), "remark": "客户退货",
                      "product_id": [str(p1)], "qty": ["1"]},
                follow_redirects=False,
            )
            loc = r.headers.get("location", "")
            check("退货草稿创建成功", r.status_code == 302 and "/inbound/" in loc, loc)
            ret_id = int(loc.split("/inbound/")[1].split("?")[0])
            ret = services.get_in_order(ret_id)
            check("类型为 return_in 且引用原单",
                  ret["order_type"] == "return_in" and ret["source_out_order_id"] == out1, str(ret["order_type"]))
            check("草稿不增加库存", stock_of(p1) == stock_before_ret)

            print("== D4.3 确认退货（加库存 + return_in 流水）==")
            mv_before_ret = mv_sum(p1)
            r = client.post("/inbound/%d/confirm" % ret_id, follow_redirects=False)
            check("退货确认成功", "ok=" in r.headers.get("location", ""), r.headers.get("location", ""))
            check("库存 +1", stock_of(p1) == stock_before_ret + 1)
            check("流水 +1 且类型 return_in", mv_sum(p1) == mv_before_ret + 1)
            mv = db.query_one(
                "SELECT movement_type FROM stock_movements WHERE product_id=%s ORDER BY id DESC LIMIT 1", (p1,)
            )
            check("流水类型为 return_in", mv[0] == "return_in", str(mv))

            print("== D4.4 累计退货上限 ==")
            items = services.returnable_items(out1)
            check("可退量更新为 1", items[0]["remaining"] == 1 and items[0]["returned"] == 1, str(items[0]))
            r = client.post(
                "/inbound/return",
                data={"source_out_order_id": str(out1), "remark": "退超",
                      "product_id": [str(p1)], "qty": ["2"]},
                follow_redirects=False,
            )
            check("超过可退量被拒（渲染错误）", r.status_code == 200 and "可退数量只剩 1" in r.text)
            r = client.post(
                "/inbound/return",
                data={"source_out_order_id": str(out1), "remark": "再退一件",
                      "product_id": [str(p1)], "qty": ["1"]},
                follow_redirects=False,
            )
            check("退剩余 1 件允许", r.status_code == 302)
            ret2 = int(r.headers.get("location", "").split("/inbound/")[1].split("?")[0])
            client.post("/inbound/%d/confirm" % ret2, follow_redirects=False)
            items = services.returnable_items(out1)
            check("全部退完后可退量为 0", items[0]["remaining"] == 0, str(items[0]))

            print("== D4.5 未确认的出库单不能退货 ==")
            r = client.post(
                "/outbound",
                data={"order_type": "sale", "customer_name": "草稿单", "remark": "",
                      "product_id": [str(p1), "", "", "", ""], "qty": ["1", "", "", "", ""],
                      "unit_price": ["", "", "", "", ""]},
                follow_redirects=False,
            )
            draft_out = oid_of(r)
            try:
                services.returnable_items(draft_out)
                check("草稿出库单不能退货", False, "竟然允许了")
            except services.BusinessError as exc:
                check("草稿出库单不能退货", "只有已确认" in str(exc), str(exc))

            print("== D4.6 一致性 ==")
            bad = db.query_one(
                "SELECT COUNT(*) FROM (SELECT p.id FROM products p "
                "LEFT JOIN stock_movements m ON m.product_id=p.id "
                "GROUP BY p.id, p.stock HAVING p.stock <> COALESCE(SUM(m.qty_delta),0)) t"
            )
            check("全库库存恒等式仍成立", int(bad[0]) == 0, str(bad[0]))
            check("p1 的 Σ流水 = 当前库存", mv_sum(p1) == stock_of(p1))
    finally:
        try:
            from app import db as _db

            _db.stop()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(TMP_DB, ignore_errors=True)

    out_dir = REPO / "docs" / "报告素材" / "D3-D4-outbound"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = [
        "# D3–D4 出库事务与退货冲销：集成测试证据",
        "",
        "- 脚本：`scripts/test_outbound.py`（跑在数据库副本上，跑完删除）",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "",
        "| # | 用例 | 结果 | 备注 |",
        "| --- | --- | --- | --- |",
    ]
    for i, (name, ok, detail) in enumerate(RESULTS, 1):
        md.append("| %d | %s | %s | %s |" % (i, name, "PASS" if ok else "**FAIL**", detail.replace("|", "/")))
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    md += ["", "**合计：%d 项，%d 通过，%d 失败。**" % (len(RESULTS), passed, len(RESULTS) - passed), ""]
    (out_dir / "outbound-test.md").write_text("\n".join(md), encoding="utf-8")

    failed = [r for r in RESULTS if not r[1]]
    print("\n==== 汇总：%d 项，%d 通过，%d 失败 ====" % (len(RESULTS), passed, len(failed)))
    for name, _, detail in failed:
        print("  FAIL:", name, "|", detail)
    print("证据写入：", out_dir / "outbound-test.md")
    return 0 if not failed else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
