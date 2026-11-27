"""D5–D7 验收：库存台账、统计看板、防重复提交。

跑在数据库副本上（复制 → 测试 → 删除），不污染演示库。

台账部分重点验证"累计结存在全历史上算、再按区间截取"：
  - 每一行的 running_total 必须等于该行的 qty_after（这是流水表的自洽约束）；
  - 带起始日期时，期初 = 该日期之前的累计和，且 期末 = 期初 + 期间净变动；
  - 不带条件时，期末必须等于商品当前库存。
"""

from __future__ import annotations

import os
import shutil
import sys
import traceback
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

HOME = Path.home()
REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

SRC_DB = HOME / "seekdb-labs" / "app-data" / "app.db"
TMP_DB = HOME / "seekdb-labs" / "app-data" / "app_test_d567.db"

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
from app.main import app  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print("   [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))


def login(client: TestClient, username: str, password: str = "Lab@2026"):
    client.cookies.clear()
    return client.post("/login", data={"username": username, "password": password}, follow_redirects=False)


def main() -> int:  # noqa: C901
    try:
        with TestClient(app) as client:
            login(client, "admin1")

            print("== D5.1 台账：逐行累计结存 == 流水 qty_after ==")
            # 找一个流水较多的商品
            row = db.query_one(
                "SELECT product_id, COUNT(*) c FROM stock_movements GROUP BY product_id ORDER BY c DESC LIMIT 1"
            )
            pid, mv_count = row[0], row[1]
            ledger = services.product_ledger(pid)
            check("台账返回行数 = 该商品流水数", len(ledger["rows"]) == mv_count,
                  "%d vs %d" % (len(ledger["rows"]), mv_count))
            mismatched = [r for r in ledger["rows"] if r["running_total"] != r["qty_after"]]
            check("每行 running_total == qty_after", not mismatched,
                  "不一致 %d 行" % len(mismatched))
            stock = int(db.query_one("SELECT stock FROM products WHERE id=%s", (pid,))[0])
            check("无时间条件时期末结存 = 当前库存", ledger["closing"] == stock,
                  "%d vs %d" % (ledger["closing"], stock))
            check("期初为 0（全历史）", ledger["opening"] == 0, str(ledger["opening"]))
            check("期末 = 期初 + 入库 − 出库",
                  ledger["closing"] == ledger["opening"] + ledger["inflow"] - ledger["outflow"])

            print("== D5.2 台账：带起始日期（期初要按历史累计）==")
            dates = db.query_all(
                "SELECT DATE(created_at) d FROM stock_movements WHERE product_id=%s "
                "ORDER BY created_at LIMIT 3", (pid,)
            )
            mid = str(dates[1][0])
            ledger2 = services.product_ledger(pid, date_from=mid)
            before = int(db.query_one(
                "SELECT COALESCE(SUM(qty_delta),0) FROM stock_movements "
                "WHERE product_id=%s AND created_at < %s", (pid, mid)
            )[0])
            check("期初 = 该日期之前的累计和", ledger2["opening"] == before,
                  "%d vs %d" % (ledger2["opening"], before))
            check("期末仍等于当前库存", ledger2["closing"] == stock, str(ledger2["closing"]))
            check("过滤后行数变少", len(ledger2["rows"]) < mv_count,
                  "%d < %d" % (len(ledger2["rows"]), mv_count))
            if ledger2["rows"]:
                check("区间内首行累计结存 = 期初 + 首行变动",
                      ledger2["rows"][0]["running_total"] == before + ledger2["rows"][0]["qty_delta"],
                      "%s vs %s" % (ledger2["rows"][0]["running_total"], before + ledger2["rows"][0]["qty_delta"]))

            print("== D5.3 台账：分页 ==")
            page1 = services.product_ledger(pid, page=1, page_size=5)
            page2 = services.product_ledger(pid, page=2, page_size=5)
            check("第 1 页 5 行", len(page1["rows"]) == min(5, mv_count))
            check("第 2 页与第 1 页不重复",
                  not ({r["id"] for r in page1["rows"]} & {r["id"] for r in page2["rows"]}))
            check("总条数一致", page1["total"] == page2["total"] == mv_count)

            print("== D5.4 台账页面与权限 ==")
            r = client.get("/products/%d/ledger" % pid)
            check("台账页可访问", r.status_code == 200 and "库存台账" in r.text)
            check("页面含期末结存", "期末结存" in r.text)
            r = client.get("/products/%d/ledger?date_from=2026-09-15&date_to=2026-10-15" % pid)
            check("带日期过滤可访问", r.status_code == 200)
            login(client, "view1")
            check("viewer 访问台账 403", client.get("/products/%d/ledger" % pid, follow_redirects=False).status_code == 403)
            login(client, "admin1")

            print("== D6.1 看板数字与库内一致 ==")
            stats = services.dashboard_stats(with_cost=True)
            db_products = int(db.query_one("SELECT COUNT(*) FROM products")[0])
            db_stock = int(db.query_one("SELECT COALESCE(SUM(stock),0) FROM products")[0])
            db_low = int(db.query_one(
                "SELECT COUNT(*) FROM products WHERE stock <= safety_stock AND status='on_sale'")[0])
            db_value = float(db.query_one("SELECT COALESCE(SUM(price*stock),0) FROM products")[0])
            check("商品总数一致", stats["products"] == db_products, "%d vs %d" % (stats["products"], db_products))
            check("库存总量一致", stats["stock_total"] == db_stock)
            check("库存金额一致", abs(stats["stock_value"] - db_value) < 0.01,
                  "%s vs %s" % (stats["stock_value"], db_value))
            check("低库存数一致", stats["low_stock_count"] == db_low,
                  "%d vs %d" % (stats["low_stock_count"], db_low))
            check("低库存列表非空且都满足条件",
                  all(p["stock"] <= p["safety_stock"] for p in stats["low_stock"]) and bool(stats["low_stock"]))
            check("趋势为 30 天", len(stats["trend"]) == 30, str(len(stats["trend"])))
            trend_sum = sum(t["inflow"] for t in stats["trend"])
            db_in = int(db.query_one(
                "SELECT COALESCE(SUM(qty_delta),0) FROM stock_movements "
                "WHERE qty_delta > 0 AND created_at >= DATE_SUB(CURDATE(), INTERVAL 29 DAY)")[0])
            check("30 天入库合计一致", trend_sum == db_in, "%d vs %d" % (trend_sum, db_in))
            check("Top 出库按数量降序",
                  all(stats["top_out"][i]["qty"] >= stats["top_out"][i + 1]["qty"]
                      for i in range(len(stats["top_out"]) - 1)))
            check("分类数量 = 12", len(stats["categories"]) == 12, str(len(stats["categories"])))

            print("== D6.2 看板页面与成本口径隔离 ==")
            r = client.get("/dashboard")
            check("admin 可看板且含成本卡片", r.status_code == 200 and "库存成本" in r.text)
            login(client, "op1")
            r = client.get("/dashboard")
            check("operator 可看板", r.status_code == 200)
            check("operator 看不到成本卡片", "库存成本" not in r.text)
            login(client, "view1")
            check("viewer 访问看板 403", client.get("/dashboard", follow_redirects=False).status_code == 403)

            print("== D7.1 表单带一次性令牌 ==")
            login(client, "op1")
            page = client.get("/inbound/new").text
            check("入库表单含 form_token", 'name="form_token"' in page)
            token = page.split('name="form_token" value="')[1].split('"')[0]
            check("令牌长度合理", len(token) >= 16, str(len(token)))

            print("== D7.2 双击提交只建一张单 ==")
            supplier_id = db.query_one("SELECT id FROM suppliers ORDER BY id LIMIT 1")[0]
            product_id = db.query_one(
                "SELECT id FROM products WHERE status='on_sale' AND stock > 5 ORDER BY id LIMIT 1")[0]
            before = int(db.query_one("SELECT COUNT(*) FROM stock_in_orders")[0])
            form = {
                "supplier_id": str(supplier_id), "remark": "双击测试",
                "product_id": [str(product_id), "", "", "", ""],
                "qty": ["2", "", "", "", ""], "unit_price": ["10.00", "", "", "", ""],
                "form_token": token,
            }
            r1 = client.post("/inbound", data=form, follow_redirects=False)
            r2 = client.post("/inbound", data=form, follow_redirects=False)
            after = int(db.query_one("SELECT COUNT(*) FROM stock_in_orders")[0])
            check("第一次提交成功（302）", r1.status_code == 302, r1.headers.get("location", ""))
            check("第二次提交被拦（200 + 提示）", r2.status_code == 200 and "重复提交" in r2.text)
            check("只新增了 1 张单", after - before == 1, "新增 %d" % (after - before))

            print("== D7.3 伪造/缺失令牌被拦 ==")
            r = client.post("/inbound", data={**form, "form_token": "forged-token"}, follow_redirects=False)
            check("伪造令牌被拦", r.status_code == 200 and "重复提交" in r.text)
            r = client.post("/inbound", data={**form, "form_token": ""}, follow_redirects=False)
            check("缺失令牌被拦", r.status_code == 200 and "重复提交" in r.text)
            check("拦截后单据数不变", int(db.query_one("SELECT COUNT(*) FROM stock_in_orders")[0]) == after)

            print("== D7.4 令牌只能用一次（出库单同理）==")
            page = client.get("/outbound/new").text
            otoken = page.split('name="form_token" value="')[1].split('"')[0]
            out_form = {
                "order_type": "sale", "customer_name": "双击客户", "remark": "",
                "product_id": [str(product_id), "", "", "", ""],
                "qty": ["1", "", "", "", ""], "unit_price": ["", "", "", "", ""],
                "form_token": otoken,
            }
            n_before = int(db.query_one("SELECT COUNT(*) FROM stock_out_orders")[0])
            client.post("/outbound", data=out_form, follow_redirects=False)
            client.post("/outbound", data=out_form, follow_redirects=False)
            n_after = int(db.query_one("SELECT COUNT(*) FROM stock_out_orders")[0])
            check("出库单也只新增 1 张", n_after - n_before == 1, "新增 %d" % (n_after - n_before))

            print("== D7.5 确认动作的等幂（已有机制回归）==")
            order_id = int(db.query_one(
                "SELECT id FROM stock_in_orders WHERE status='draft' ORDER BY id DESC LIMIT 1")[0])
            stock_before = int(db.query_one(
                "SELECT stock FROM products WHERE id=%s", (product_id,))[0])
            c1 = client.post("/inbound/%d/confirm" % order_id, follow_redirects=False)
            stock_mid = int(db.query_one("SELECT stock FROM products WHERE id=%s", (product_id,))[0])
            c2 = client.post("/inbound/%d/confirm" % order_id, follow_redirects=False)
            stock_after = int(db.query_one("SELECT stock FROM products WHERE id=%s", (product_id,))[0])
            check("第一次确认成功", "ok=" in c1.headers.get("location", ""))
            check("第二次确认被拒", "error=" in c2.headers.get("location", ""))
            check("库存只增加一次", stock_after == stock_mid, "%d -> %d" % (stock_mid, stock_after))

            print("== D7.6 令牌不会无限增长 ==")
            for _ in range(5):
                idempotency.issue("probe")
            st = idempotency.stats()
            check("存活令牌数可观测", st["alive"] >= 5, str(st))
    finally:
        try:
            from app import db as _db

            _db.stop()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(TMP_DB, ignore_errors=True)

    out_dir = REPO / "docs" / "报告素材" / "D5-D7-ledger"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = [
        "# D5–D7 台账 / 看板 / 防重复提交：集成测试证据",
        "",
        "- 脚本：`scripts/test_ledger_stats.py`（数据库副本，跑完删除）",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "",
        "| # | 用例 | 结果 | 备注 |",
        "| --- | --- | --- | --- |",
    ]
    for i, (name, ok, detail) in enumerate(RESULTS, 1):
        md.append("| %d | %s | %s | %s |" % (i, name, "PASS" if ok else "**FAIL**", detail.replace("|", "/")))
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    md += ["", "**合计：%d 项，%d 通过，%d 失败。**" % (len(RESULTS), passed, len(RESULTS) - passed), ""]
    (out_dir / "ledger-stats-test.md").write_text("\n".join(md), encoding="utf-8")

    failed = [r for r in RESULTS if not r[1]]
    print("\n==== 汇总：%d 项，%d 通过，%d 失败 ====" % (len(RESULTS), passed, len(failed)))
    for name, _, detail in failed:
        print("  FAIL:", name, "|", detail)
    print("证据写入：", out_dir / "ledger-stats-test.md")
    return 0 if not failed else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
