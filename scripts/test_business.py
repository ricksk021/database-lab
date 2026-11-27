"""D1–D2 验收：商品/分类/供应商 CRUD 与入库单事务的集成测试。

隔离做法：把应用库目录**整份复制**到一个临时目录，通过 DBLAB_DATA_DIR 指过去再导入 app。
这样测试可以随便造数据，跑完删掉临时目录，演示库不受影响、测试也可重复执行。

覆盖：
  D1 分类/供应商/商品的新增、校验、唯一冲突、删除保护、描述变更触发向量重建、成本列隔离
  D2 入库单：草稿不动库存 → 确认后同事务更新库存与流水；重复确认、空单、重复商品、作废、删除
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
TMP_DB = HOME / "seekdb-labs" / "app-data" / "app_test_run.db"

if not SRC_DB.exists():
    print("找不到应用库：", SRC_DB)
    raise SystemExit(2)
if TMP_DB.exists():
    shutil.rmtree(TMP_DB)


def _ignore_special(directory, names):
    """跳过 unix socket 与 run/ 目录（里面是上一次运行留下的 sock/pid，复制会报错也无意义）。"""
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
PASSWORD = "Lab@2026"


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print("   [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))


def login(client: TestClient, username: str, password: str = PASSWORD):
    client.cookies.clear()
    return client.post("/login", data={"username": username, "password": password}, follow_redirects=False)


def stock_of(product_id: int) -> int:
    return int(db.query_one("SELECT stock FROM products WHERE id = %s", (product_id,))[0])


def movement_sum(product_id: int) -> int:
    row = db.query_one("SELECT COALESCE(SUM(qty_delta),0) FROM stock_movements WHERE product_id=%s", (product_id,))
    return int(row[0])


def main() -> int:  # noqa: C901
    ts = datetime.now().strftime("%H%M%S")
    try:
        with TestClient(app) as client:
            login(client, "admin1")

            print("== D1.1 分类 ==")
            cat_name = "测试分类_%s" % ts
            r = client.post("/categories", data={"name": cat_name, "description": "冒烟", "sort_order": "999"},
                            follow_redirects=False)
            check("新增分类成功", r.status_code == 302 and "ok=" in r.headers.get("location", ""))
            cat = db.query_one("SELECT id FROM categories WHERE name=%s", (cat_name,))
            check("分类已入库", cat is not None)
            cat_id = cat[0]
            r = client.post("/categories", data={"name": cat_name, "sort_order": "0"}, follow_redirects=False)
            check("重复分类名被拒（提示而非 500）", "error=" in r.headers.get("location", ""),
                  r.headers.get("location", ""))
            r = client.post("/categories", data={"name": "   ", "sort_order": "0"}, follow_redirects=False)
            check("空分类名被拒", "error=" in r.headers.get("location", ""))

            print("== D1.2 供应商 ==")
            sup_code = "TSUP%s" % ts[:5]
            r = client.post("/suppliers", data={"code": sup_code, "name": "测试供应商" + ts,
                                                "contact_name": "张三", "phone": "010-0000"},
                            follow_redirects=False)
            check("新增供应商成功", r.status_code == 302 and "ok=" in r.headers.get("location", ""))
            sup = db.query_one("SELECT id FROM suppliers WHERE code=%s", (sup_code,))
            check("供应商已入库", sup is not None)
            sup_id = sup[0]
            r = client.post("/suppliers", data={"code": sup_code, "name": "重复编码"}, follow_redirects=False)
            check("重复供应商编码被拒", "error=" in r.headers.get("location", ""))

            print("== D1.3 商品新增（含期初库存与向量）==")
            sku = "T-%s" % ts
            r = client.post(
                "/products",
                data={"sku": sku, "name": "测试用静音小台灯", "description": "宿舍床头可夹，USB供电，静音开关",
                      "category_id": str(cat_id), "price": "39.90", "safety_stock": "5",
                      "status": "on_sale", "image_url": "", "initial_stock": "7"},
                follow_redirects=False,
            )
            check("新增商品成功", r.status_code == 302 and "ok=" in r.headers.get("location", ""),
                  r.headers.get("location", ""))
            prod = db.query_one("SELECT id, stock, embedding IS NOT NULL FROM products WHERE sku=%s", (sku,))
            check("商品已入库", prod is not None)
            product_id = prod[0]
            check("初始库存=7", prod[1] == 7, "stock=%s" % prod[1])
            check("向量非空", bool(prod[2]))
            check("期初流水 +7（恒等式成立）", movement_sum(product_id) == 7 and stock_of(product_id) == 7)

            r = client.post(
                "/products",
                data={"sku": sku + "X", "name": "非法价格商品", "description": "x", "category_id": str(cat_id),
                      "price": "-5", "safety_stock": "1", "status": "on_sale", "initial_stock": "0"},
                follow_redirects=False,
            )
            check("负价格被拒（渲染表单错误，不 500）", r.status_code == 200 and "不能为负数" in r.text)
            r = client.post(
                "/products",
                data={"sku": sku, "name": "重复SKU", "description": "x", "category_id": str(cat_id),
                      "price": "1", "safety_stock": "1", "status": "on_sale", "initial_stock": "0"},
                follow_redirects=False,
            )
            check("重复 SKU 被拒", r.status_code == 200 and "已存在" in r.text)

            print("== D1.4 修改商品触发向量重建 ==")
            before = db.query_one("SELECT embedding FROM products WHERE id=%s", (product_id,))[0]
            r = client.post(
                "/products/%d" % product_id,
                data={"name": "测试用静音小台灯", "description": "厨房台面可用的防水灯具，易擦洗，适合油烟环境",
                      "category_id": str(cat_id), "price": "41.00", "safety_stock": "5",
                      "status": "on_sale", "image_url": ""},
                follow_redirects=False,
            )
            check("修改商品成功", r.status_code == 302)
            after = db.query_one("SELECT embedding, price FROM products WHERE id=%s", (product_id,))
            check("描述变化后向量已重建", str(before) != str(after[0]))
            check("价格已更新", float(after[1]) == 41.00, str(after[1]))
            check("修改不动库存", stock_of(product_id) == 7)

            print("== D1.4b 索引刷新失败不能把'保存成功'变成报错 ==")
            # 直接替换服务层里的刷新函数，模拟"刷新失败"——数据已提交，但索引没刷成功
            orig_refresh = services.refresh_vector_index
            services.refresh_vector_index = lambda: (False, 0.0)
            try:
                r = client.post(
                    "/products/%d" % product_id,
                    data={"name": "测试用静音小台灯", "description": "换了描述但刷新会失败",
                          "category_id": str(cat_id), "price": "41.00", "safety_stock": "5",
                          "status": "on_sale", "image_url": ""},
                    follow_redirects=False,
                )
                loc = unquote(r.headers.get("location", ""))
                check("刷新失败时仍返回 302（不是 500）", r.status_code == 302, "status=%d" % r.status_code)
                check("提示里说明索引滞后", "滞后" in loc, loc)
                saved = db.query_one("SELECT description FROM products WHERE id=%s", (product_id,))
                check("数据确实已保存", saved[0] == "换了描述但刷新会失败", str(saved[0]))
            finally:
                services.refresh_vector_index = orig_refresh

            # 跳过开关
            os.environ["DBLAB_SKIP_INDEX_REFRESH"] = "1"
            try:
                ok_flag, _ = services.refresh_vector_index()
                check("DBLAB_SKIP_INDEX_REFRESH=1 时刷新被跳过", ok_flag is False)
            finally:
                os.environ.pop("DBLAB_SKIP_INDEX_REFRESH", None)

            print("== D1.5 删除保护 ==")
            r = client.post("/categories/%d/delete" % cat_id, follow_redirects=False)
            check("被商品引用的分类不能删", "error=" in r.headers.get("location", ""))
            r = client.post("/products/%d/delete" % product_id, follow_redirects=False)
            check("有流水的商品不能删", "error=" in r.headers.get("location", ""),
                  r.headers.get("location", ""))

            r = client.post(
                "/products",
                data={"sku": sku + "-D", "name": "待删除商品", "description": "无库存无流水",
                      "category_id": str(cat_id), "price": "9.9", "safety_stock": "1",
                      "status": "on_sale", "initial_stock": "0"},
                follow_redirects=False,
            )
            del_id = db.query_one("SELECT id FROM products WHERE sku=%s", (sku + "-D",))[0]
            r = client.post("/products/%d/delete" % del_id, follow_redirects=False)
            check("无引用商品可删除", "ok=" in r.headers.get("location", ""),
                  r.headers.get("location", ""))

            print("== D1.6 成本列隔离（C4）==")
            login(client, "admin1")
            admin_page = client.get("/suppliers").text
            check("admin 能看到「供货价」列", "供货价" in admin_page)
            login(client, "op1")
            op_page = client.get("/suppliers").text
            # 注意：页脚提示里会出现"供货价"三个字，所以断言要看表头而不是任意子串
            check("operator 看不到供货价列", "供货价（最低 / 平均）" not in op_page)
            check("operator 能看到供应商列表但提示成本仅管理员可见", "仅管理员可见" in op_page)

            print("== D2.1 创建草稿（不动库存）==")
            login(client, "op1")
            base_stock = stock_of(product_id)
            base_mv = movement_sum(product_id)
            r = client.post(
                "/inbound",
                data={
                    "supplier_id": str(sup_id), "remark": "测试草稿",
                    "product_id": [str(product_id), "", "", "", ""],
                    "qty": ["5", "", "", "", ""],
                    "unit_price": ["30.00", "", "", "", ""],
                },
                follow_redirects=False,
            )
            loc = r.headers.get("location", "")
            check("创建入库草稿成功", r.status_code == 302 and "/inbound/" in loc, loc)
            order_id = int(loc.strip("/").split("/")[1].split("?")[0])
            order = services.get_in_order(order_id)
            check("状态为 draft", order["status"] == "draft")
            check("草稿不改变库存", stock_of(product_id) == base_stock)
            check("草稿不写流水", movement_sum(product_id) == base_mv)
            check("金额 = 5 × 30.00", abs(order["total_amount"] - 150.0) < 0.01, str(order["total_amount"]))

            print("== D2.2 确认（同事务更新库存+流水）==")
            r = client.post("/inbound/%d/confirm" % order_id, follow_redirects=False)
            check("确认成功", "ok=" in r.headers.get("location", ""), r.headers.get("location", ""))
            order = services.get_in_order(order_id)
            check("状态变为 confirmed", order["status"] == "confirmed")
            check("确认人已记录", order["confirmed_by"] is not None)
            check("库存 +5", stock_of(product_id) == base_stock + 5, str(stock_of(product_id)))
            check("流水 +5 且恒等式成立",
                  movement_sum(product_id) == base_mv + 5 and movement_sum(product_id) == stock_of(product_id))
            mv = db.query_one(
                "SELECT movement_type, ref_type, ref_id FROM stock_movements "
                "WHERE product_id=%s ORDER BY id DESC LIMIT 1", (product_id,)
            )
            check("流水类型/来源正确", mv[0] == "purchase_in" and mv[1] == "stock_in" and mv[2] == order_id, str(mv))

            print("== D2.3 重复确认 / 越权 / 空单 ==")
            r = client.post("/inbound/%d/confirm" % order_id, follow_redirects=False)
            check("重复确认被拒", "error=" in r.headers.get("location", ""),
                  r.headers.get("location", ""))
            check("重复确认未改变库存", stock_of(product_id) == base_stock + 5)

            login(client, "view1")
            r = client.get("/inbound", follow_redirects=False)
            check("viewer 不能访问入库单（403）", r.status_code == 403, "status=%d" % r.status_code)

            login(client, "op1")
            r = client.post("/inbound", data={"supplier_id": str(sup_id), "remark": "空单",
                                              "product_id": ["", "", "", "", ""],
                                              "qty": ["", "", "", "", ""],
                                              "unit_price": ["", "", "", "", ""]},
                            follow_redirects=False)
            check("空明细被拒（渲染错误）", r.status_code == 200 and "至少要有一行有效明细" in r.text)
            r = client.post("/inbound", data={"supplier_id": str(sup_id), "remark": "重复商品",
                                              "product_id": [str(product_id), str(product_id), "", "", ""],
                                              "qty": ["1", "2", "", "", ""],
                                              "unit_price": ["10", "10", "", "", ""]},
                            follow_redirects=False)
            check("同一单重复商品被拒", r.status_code == 200 and "只能出现一次" in r.text)
            r = client.post("/inbound", data={"supplier_id": str(sup_id), "remark": "非法数量",
                                              "product_id": [str(product_id), "", "", "", ""],
                                              "qty": ["0", "", "", "", ""],
                                              "unit_price": ["10", "", "", "", ""]},
                            follow_redirects=False)
            check("数量为 0 被拒", r.status_code == 200 and "不能小于 1" in r.text)

            print("== D2.4 作废与删除 ==")
            r = client.post("/inbound", data={"supplier_id": str(sup_id), "remark": "待作废",
                                              "product_id": [str(product_id), "", "", "", ""],
                                              "qty": ["2", "", "", "", ""],
                                              "unit_price": ["20", "", "", "", ""]},
                            follow_redirects=False)
            oid2 = int(r.headers.get("location", "").strip("/").split("/")[1].split("?")[0])
            stock_before_cancel = stock_of(product_id)
            r = client.post("/inbound/%d/cancel" % oid2, follow_redirects=False)
            check("草稿可作废", services.get_in_order(oid2)["status"] == "cancelled")
            check("作废不影响库存", stock_of(product_id) == stock_before_cancel)
            r = client.post("/inbound/%d/delete" % oid2, follow_redirects=False)
            check("已作废单据不能删除", "error=" in r.headers.get("location", ""))

            r = client.post("/inbound", data={"supplier_id": str(sup_id), "remark": "待删除",
                                              "product_id": [str(product_id), "", "", "", ""],
                                              "qty": ["3", "", "", "", ""],
                                              "unit_price": ["20", "", "", "", ""]},
                            follow_redirects=False)
            oid3 = int(r.headers.get("location", "").strip("/").split("/")[1].split("?")[0])
            r = client.post("/inbound/%d/delete" % oid3, follow_redirects=False)
            check("草稿可删除", "ok=" in r.headers.get("location", ""), r.headers.get("location", ""))
            check("单据已删除", services.get_in_order(oid3) is None)
            left = db.query_one("SELECT COUNT(*) FROM stock_in_items WHERE order_id=%s", (oid3,))
            check("明细级联删除", int(left[0]) == 0, str(left))

            print("== D2.5 全局一致性 ==")
            bad = db.query_one(
                "SELECT COUNT(*) FROM (SELECT p.id FROM products p "
                "LEFT JOIN stock_movements m ON m.product_id=p.id "
                "GROUP BY p.id, p.stock HAVING p.stock <> COALESCE(SUM(m.qty_delta),0)) t"
            )
            check("全库库存恒等式仍成立", int(bad[0]) == 0, str(bad[0]))
    finally:
        # 无论成败都删掉临时库副本，避免占空间
        try:
            from app import db as _db

            _db.stop()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(TMP_DB, ignore_errors=True)

    # ---- 证据 ----
    out_dir = REPO / "docs" / "报告素材" / "D1-D2-crud"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = [
        "# D1–D2 商品/分类/供应商 CRUD 与入库单事务：集成测试证据",
        "",
        "- 脚本：`scripts/test_business.py`（FastAPI TestClient，跑在**数据库副本**上，跑完删除）",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "",
        "| # | 用例 | 结果 | 备注 |",
        "| --- | --- | --- | --- |",
    ]
    for i, (name, ok, detail) in enumerate(RESULTS, 1):
        md.append("| %d | %s | %s | %s |" % (i, name, "PASS" if ok else "**FAIL**", detail.replace("|", "/")))
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    md += ["", "**合计：%d 项，%d 通过，%d 失败。**" % (len(RESULTS), passed, len(RESULTS) - passed), ""]
    (out_dir / "business-test.md").write_text("\n".join(md), encoding="utf-8")

    failed = [r for r in RESULTS if not r[1]]
    print("\n==== 汇总：%d 项，%d 通过，%d 失败 ====" % (len(RESULTS), passed, len(failed)))
    for name, _, detail in failed:
        print("  FAIL:", name, "|", detail)
    print("证据写入：", out_dir / "business-test.md")
    return 0 if not failed else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
