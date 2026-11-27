"""G1 冒烟测试：用 pytest 跑通"登录 → 检索 → 单据 → 台账 → 看板 → 权限"主链路。

定位：这是**快速回归**（每次改完代码跑一遍，几十秒），
完整的 242 项断言分布在 scripts/test_*.py 里（每个都带证据文件）。
"""

from __future__ import annotations

import pytest

from app import db, services


@pytest.fixture
def anon(client):
    client.cookies.clear()
    return client


# --------------------------------------------------------------------------- #
# 1. 基础可用性
# --------------------------------------------------------------------------- #
def test_healthz_ok(anon):
    payload = anon.get("/healthz").json()
    assert payload["app"] == "ok"
    assert payload["db"] == "ok"
    assert payload["products"] == 200


def test_unauthenticated_redirects_to_login(anon):
    for path in ("/", "/dashboard", "/products"):
        resp = anon.get(path, follow_redirects=False)
        assert resp.status_code == 302, path
        assert "/login" in resp.headers["location"]


def test_login_failure_shows_error(anon):
    resp = anon.post("/login", data={"username": "admin1", "password": "wrong"}, follow_redirects=False)
    assert resp.status_code == 200
    assert "用户名或口令不正确" in resp.text


# --------------------------------------------------------------------------- #
# 2. 认证与权限
# --------------------------------------------------------------------------- #
def test_admin_sees_user_management(as_admin):
    assert "用户列表" in as_admin.get("/admin/users").text


def test_viewer_blocked_from_internal_pages(as_viewer):
    for path in ("/admin/users", "/products", "/inbound", "/outbound", "/dashboard"):
        assert as_viewer.get(path, follow_redirects=False).status_code == 403, path


def test_operator_blocked_from_user_management(as_operator):
    assert as_operator.get("/admin/users", follow_redirects=False).status_code == 403


# --------------------------------------------------------------------------- #
# 3. 检索
# --------------------------------------------------------------------------- #
def test_semantic_search_returns_results(as_admin):
    payload = as_admin.get("/api/search?q=给猫玩的玩具&top_k=5").json()
    assert payload["mode"] == "semantic"
    assert len(payload["results"]) > 0
    assert payload["results"][0]["distance"] <= payload["results"][-1]["distance"]


def test_keyword_and_hybrid_modes(as_admin):
    kw = as_admin.get("/api/search?q=台灯&mode=keyword&top_k=5").json()
    hy = as_admin.get("/api/search?q=台灯&mode=hybrid&top_k=5").json()
    assert kw["results"] and hy["results"]
    assert all("台灯" in (r["name"] + r["description"]) for r in kw["results"])
    assert any(r["match"] in ("both", "semantic") for r in hy["results"])


def test_viewer_search_hides_exact_stock(as_viewer):
    payload = as_viewer.get("/api/search?q=台灯&top_k=5").json()
    assert payload["results"]
    assert all("stock" not in r for r in payload["results"])
    assert all(r["stock_level"] in ("有货", "紧张", "无货") for r in payload["results"])


def test_viewer_never_sees_off_sale(as_viewer):
    off = db.query_one("SELECT id FROM products WHERE status='off_sale' ORDER BY id LIMIT 1")
    assert off is not None
    for mode in ("semantic", "keyword", "hybrid"):
        payload = as_viewer.get("/api/search?q=鼠标&mode=%s&top_k=50" % mode).json()
        assert off[0] not in [r["id"] for r in payload["results"]], mode


# --------------------------------------------------------------------------- #
# 4. 单据事务
# --------------------------------------------------------------------------- #
def test_inbound_draft_then_confirm(as_operator, token):
    supplier_id = db.query_one("SELECT id FROM suppliers ORDER BY id LIMIT 1")[0]
    product = db.query_one("SELECT id, stock FROM products WHERE status='on_sale' AND stock > 5 ORDER BY id LIMIT 1")
    product_id, before = product[0], int(product[1])
    draft_token = token(as_operator, "/inbound/new")
    resp = as_operator.post(
        "/inbound",
        data={
            "supplier_id": str(supplier_id), "remark": "pytest 草稿",
            "product_id": [str(product_id), "", "", "", ""],
            "qty": ["3", "", "", "", ""], "unit_price": ["10.00", "", "", "", ""],
            "form_token": draft_token,
        },
        follow_redirects=False,
    )
    assert resp.status_code == 302
    order_id = int(resp.headers["location"].split("/inbound/")[1].split("?")[0])
    assert services.get_in_order(order_id)["status"] == "draft"
    assert int(db.query_one("SELECT stock FROM products WHERE id=%s", (product_id,))[0]) == before

    as_operator.post("/inbound/%d/confirm" % order_id, follow_redirects=False)
    after = int(db.query_one("SELECT stock FROM products WHERE id=%s", (product_id,))[0])
    assert after == before + 3
    movement = db.query_one(
        "SELECT movement_type, ref_type FROM stock_movements WHERE product_id=%s ORDER BY id DESC LIMIT 1",
        (product_id,),
    )
    assert movement[0] == "purchase_in" and movement[1] == "stock_in"


def test_outbound_insufficient_stock_rolls_back(as_operator, token):
    product = db.query_one("SELECT id, stock FROM products WHERE status='on_sale' AND stock > 0 ORDER BY id LIMIT 1")
    product_id, stock = product[0], int(product[1])
    out_token = token(as_operator, "/outbound/new")
    resp = as_operator.post(
        "/outbound",
        data={
            "order_type": "sale", "customer_name": "pytest", "remark": "超量",
            "product_id": [str(product_id), "", "", "", ""],
            "qty": [str(stock + 1000), "", "", "", ""], "unit_price": ["1", "", "", "", ""],
            "form_token": out_token,
        },
        follow_redirects=False,
    )
    order_id = int(resp.headers["location"].split("/outbound/")[1].split("?")[0])
    confirm = as_operator.post("/outbound/%d/confirm" % order_id, follow_redirects=False)
    assert "error=" in confirm.headers["location"]
    assert int(db.query_one("SELECT stock FROM products WHERE id=%s", (product_id,))[0]) == stock
    assert services.get_out_order(order_id)["status"] == "draft"


def test_double_submit_creates_one_order(as_operator, token):
    supplier_id = db.query_one("SELECT id FROM suppliers ORDER BY id LIMIT 1")[0]
    product_id = db.query_one("SELECT id FROM products ORDER BY id LIMIT 1")[0]
    before = int(db.query_one("SELECT COUNT(*) FROM stock_in_orders")[0])
    draft_token = token(as_operator, "/inbound/new")
    form = {
        "supplier_id": str(supplier_id), "remark": "pytest 双击",
        "product_id": [str(product_id), "", "", "", ""],
        "qty": ["1", "", "", "", ""], "unit_price": ["5", "", "", "", ""],
        "form_token": draft_token,
    }
    as_operator.post("/inbound", data=form, follow_redirects=False)
    second = as_operator.post("/inbound", data=form, follow_redirects=False)
    after = int(db.query_one("SELECT COUNT(*) FROM stock_in_orders")[0])
    assert second.status_code == 200 and "重复提交" in second.text
    assert after - before == 1


# --------------------------------------------------------------------------- #
# 5. 台账 / 看板
# --------------------------------------------------------------------------- #
def test_ledger_running_total_matches_qty_after(as_admin):
    row = db.query_one(
        "SELECT product_id FROM stock_movements GROUP BY product_id ORDER BY COUNT(*) DESC LIMIT 1"
    )
    ledger = services.product_ledger(row[0])
    assert ledger["rows"]
    assert all(r["running_total"] == r["qty_after"] for r in ledger["rows"])
    assert ledger["closing"] == int(db.query_one("SELECT stock FROM products WHERE id=%s", (row[0],))[0])


def test_dashboard_totals_match_db(as_admin):
    stats = services.dashboard_stats(with_cost=True)
    assert stats["products"] == int(db.query_one("SELECT COUNT(*) FROM products")[0])
    assert stats["stock_total"] == int(db.query_one("SELECT COALESCE(SUM(stock),0) FROM products")[0])
    assert len(stats["trend"]) == 30
    assert stats["with_cost"] is True


# --------------------------------------------------------------------------- #
# 6. 详情页字段投影
# --------------------------------------------------------------------------- #
def test_product_detail_field_projection(client, login):
    # 必须是"有供货关系"的商品，否则详情页不渲染供货表，自然没有供货价表头
    pid = db.query_one(
        "SELECT p.id FROM products p JOIN product_suppliers ps ON ps.product_id = p.id "
        "WHERE p.status='on_sale' AND p.stock > 0 GROUP BY p.id ORDER BY p.id LIMIT 1"
    )[0]
    login(client, "admin1")
    admin_page = client.get("/products/%d" % pid).text
    login(client, "view1")
    viewer_page = client.get("/products/%d" % pid).text
    assert "<th>供货价</th>" in admin_page
    assert "<th>供货价</th>" not in viewer_page
    assert "库存数量仅内部可见" in viewer_page


# --------------------------------------------------------------------------- #
# 7. 相似商品推荐（E4）
# --------------------------------------------------------------------------- #
def test_similar_products_basic(as_admin):
    payload = as_admin.get("/api/products/1/similar?top_k=5").json()
    items = payload["results"]
    assert len(items) == 5
    assert all(item["id"] != 1 for item in items), "推荐里不能包含商品自己"
    assert all(items[i]["distance"] <= items[i + 1]["distance"] for i in range(len(items) - 1))
    assert all(0 <= item["similarity"] <= 1 for item in items)


def test_similar_products_viewer_projection(client, login):
    login(client, "view1")
    payload = client.get("/api/products/1/similar?top_k=5").json()
    assert payload["results"]
    assert all("stock" not in item for item in payload["results"]), "viewer 不应拿到精确库存"
    assert all(item["status"] == "on_sale" for item in payload["results"])


def test_similar_section_rendered_on_detail(as_admin):
    page = as_admin.get("/products/1").text
    assert "相似商品推荐" in page
    assert "相似度" in page

# --------------------------------------------------------------------------- #
# 8. SQL 查询台（F4）与 500 兜底（F3）
# --------------------------------------------------------------------------- #
def test_query_console_admin_only(as_admin, as_operator=None):
    page = as_admin.get("/admin/query?qid=Q1")
    assert page.status_code == 200
    assert "预设查询" in page.text and "SELECT" in page.text


def test_query_console_rejects_operator(as_operator):
    assert as_operator.get("/admin/query", follow_redirects=False).status_code == 403


def test_query_console_unknown_id(as_admin):
    page = as_admin.get("/admin/query?qid=Q999")
    assert page.status_code == 200 and "不存在" in page.text


def test_order_detail_pages_render(as_operator, token):
    """回归：单据详情页必须能真正渲染（曾因模板里 order.items 命中 dict 方法而 500）。"""
    supplier_id = db.query_one("SELECT id FROM suppliers ORDER BY id LIMIT 1")[0]
    product_id = db.query_one("SELECT id FROM products ORDER BY id LIMIT 1")[0]

    draft = as_operator.post(
        "/inbound",
        data={"supplier_id": str(supplier_id), "remark": "详情页渲染",
              "product_id": [str(product_id), "", "", "", ""],
              "qty": ["1", "", "", "", ""], "unit_price": ["5", "", "", "", ""],
              "form_token": token(as_operator, "/inbound/new")},
        follow_redirects=False,
    )
    in_id = int(draft.headers["location"].split("/inbound/")[1].split("?")[0])
    page = as_operator.get("/inbound/%d" % in_id)
    assert page.status_code == 200
    assert "明细" in page.text and "确认入库" in page.text

    out = as_operator.post(
        "/outbound",
        data={"order_type": "sale", "customer_name": "详情页", "remark": "",
              "product_id": [str(product_id), "", "", "", ""],
              "qty": ["1", "", "", "", ""], "unit_price": ["", "", "", "", ""],
              "form_token": token(as_operator, "/outbound/new")},
        follow_redirects=False,
    )
    out_id = int(out.headers["location"].split("/outbound/")[1].split("?")[0])
    page = as_operator.get("/outbound/%d" % out_id)
    assert page.status_code == 200
    assert "明细" in page.text and "确认出库" in page.text

    listing = as_operator.get("/inbound").text
    assert "built-in" not in listing, "列表页把 dict 方法渲染出来了"
