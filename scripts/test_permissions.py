"""E6 验收：权限感知的检索与展示（行级 + 列级 + 可观测）。

跑在数据库副本上（复制 → 测试 → 删除）。
重点验证三件事：
  1) 行级：viewer 看不到下架商品（列表 / 三种检索模式 / 详情页）；
  2) 列级：viewer 拿不到精确库存，只有"有货/紧张/无货"；供货价只有 admin 拿得到；
  3) 可观测：越权访问在服务端留下审计日志（能证明拦截发生在本体，而不是前端藏按钮）。
"""

from __future__ import annotations

import logging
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
TMP_DB = HOME / "seekdb-labs" / "app-data" / "app_test_e6.db"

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

from app import db, services  # noqa: E402
from app.main import app, list_products  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print("   [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))


def login(client: TestClient, username: str, password: str = "Lab@2026"):
    client.cookies.clear()
    return client.post("/login", data={"username": username, "password": password}, follow_redirects=False)


def result_names(html: str) -> list[str]:
    import re

    return [m.strip() for m in re.findall(r'class="result-name">(?:<a[^>]*>)?([^<]+)<', html)]


def main() -> int:  # noqa: C901
    try:
        with TestClient(app) as client:
            login(client, "admin1")
            on_sale = db.query_one(
                "SELECT id, name, stock, safety_stock FROM products "
                "WHERE status='on_sale' AND stock > safety_stock ORDER BY id LIMIT 1"
            )
            pid, pname, pstock, psafety = on_sale[0], on_sale[1], int(on_sale[2]), int(on_sale[3])
            off_sale = db.query_one("SELECT id, name FROM products WHERE status='off_sale' ORDER BY id LIMIT 1")
            off_id, off_name = off_sale[0], off_sale[1]
            zero = db.query_one("SELECT id, name, stock, safety_stock FROM products WHERE stock = 0 ORDER BY id LIMIT 1")
            tight = db.query_one(
                "SELECT id, name, stock, safety_stock FROM products WHERE stock > 0 AND stock <= safety_stock "
                "ORDER BY id LIMIT 1"
            )
            check("测试前置：在售/下架/零库存商品都存在",
                  bool(on_sale) and bool(off_sale) and bool(zero), "%s %s %s" % (pid, off_id, zero[0] if zero else None))

            print("== E6.1 库存状态的换算 ==")
            check("零库存 → 无货", services.stock_level(0, 10) == "无货", services.stock_level(0, 10))
            check("低于安全库存 → 紧张", services.stock_level(5, 10) == "紧张", services.stock_level(5, 10))
            check("高于安全库存 → 有货", services.stock_level(50, 10) == "有货", services.stock_level(50, 10))
            if tight:
                got = services.search_products(tight[1], role_code="viewer", top_k=20, in_stock_only=False)
                hit = [r for r in got["results"] if r["id"] == tight[0]]
                check("viewer 检索紧张商品显示「紧张」",
                      bool(hit) and hit[0]["stock_level"] == "紧张", str(hit[0]["stock_level"]) if hit else "未命中")

            print("== E6.2 列级：检索结果不返回精确库存 ==")
            v = services.search_products("台灯", role_code="viewer", top_k=5)
            a = services.search_products("台灯", role_code="admin", top_k=5)
            check("viewer 结果没有 stock 字段", all("stock" not in r for r in v["results"]))
            check("viewer 结果有 stock_level 字段", all("stock_level" in r for r in v["results"]))
            check("admin 结果有 stock 字段", all("stock" in r for r in a["results"]))
            check("admin 结果没有 stock_level 字段", all("stock_level" not in r for r in a["results"]))

            print("== E6.3 商品列表也按角色投影 ==")
            v_list = list_products("viewer")
            a_list = list_products("admin")
            check("viewer 列表项无 stock/safety_stock",
                  all("stock" not in p and "safety_stock" not in p for p in v_list))
            check("viewer 列表项有 stock_level", all("stock_level" in p for p in v_list))
            check("admin 列表项有 stock", all("stock" in p for p in a_list))
            check("viewer 列表不含下架商品", all(p["id"] != off_id for p in v_list))

            print("== E6.4 详情页：三种角色看到不同字段 ==")
            login(client, "view1")
            page_v = client.get("/products/%d" % pid)
            check("viewer 可看详情", page_v.status_code == 200)
            check("viewer 详情显示状态词而非数量", "库存数量仅内部可见" in page_v.text)
            check("viewer 详情不显示供货价列", "<th>供货价</th>" not in page_v.text)
            check("viewer 详情无台账入口", "/ledger" not in page_v.text)
            check("viewer 打开下架商品 → 404", client.get("/products/%d" % off_id).status_code == 404)

            login(client, "op1")
            page_o = client.get("/products/%d" % pid)
            check("operator 详情可看", page_o.status_code == 200)
            check("operator 详情显示精确库存", ("%d" % pstock) in page_o.text and "安全库存" in page_o.text)
            check("operator 详情有台账入口", "/ledger" in page_o.text)
            check("operator 详情不显示供货价列", "<th>供货价</th>" not in page_o.text)
            check("operator 能看到下架商品详情", client.get("/products/%d" % off_id).status_code == 200)
            op_detail = services.product_detail(pid, role_code="operator")
            check("operator 的供货关系里成本字段为 None",
                  all(s["supply_price"] is None for s in op_detail.get("suppliers", [])))
            ad_detail = services.product_detail(pid, role_code="admin")
            check("admin 的供货关系里成本字段有值",
                  all(s["supply_price"] is not None for s in ad_detail.get("suppliers", [])))

            login(client, "admin1")
            page_a = client.get("/products/%d" % pid)
            check("admin 详情显示供货价列", "<th>供货价</th>" in page_a.text)
            check("admin 详情显示精确库存", ("%d" % pstock) in page_a.text)

            print("== E6.5 行级：三种检索模式都不泄露下架商品 ==")

            login(client, "view1")
            for mode in ("semantic", "keyword", "hybrid"):
                html = client.get("/?q=%s&mode=%s&top_k=10" % (off_name, mode)).text
                names = result_names(html)
                check("viewer %s 模式结果不含下架商品" % mode, off_name not in names, " / ".join(names[:3]))

            print("== E6.6 接口层同样不泄露 ==")
            api_v = client.get("/api/search?q=台灯&top_k=5").json()
            check("viewer API 结果无 stock 键",
                  all("stock" not in r for r in api_v["results"]))
            check("viewer API 结果有 stock_level", all("stock_level" in r for r in api_v["results"]))
            login(client, "admin1")
            api_a = client.get("/api/search?q=台灯&top_k=5").json()
            check("admin API 结果有 stock 键", all("stock" in r for r in api_a["results"]))

            print("== E6.7 越权尝试留下审计日志 ==")
            captured: list[str] = []

            class _Capture(logging.Handler):
                def emit(self, record):  # noqa: ANN001
                    captured.append(record.getMessage())

            handler = _Capture()
            logging.getLogger("dblab").addHandler(handler)
            try:
                login(client, "op1")
                r = client.get("/admin/users", follow_redirects=False)
                check("operator 访问用户管理被拒（403）", r.status_code == 403, str(r.status_code))
            finally:
                logging.getLogger("dblab").removeHandler(handler)
            joined = " | ".join(captured)
            check("日志记录了 forbidden", "forbidden" in joined, joined[:120])
            check("日志包含用户名与角色", "op1" in joined and "operator" in joined, joined[:120])
            check("日志包含被访问的路径", "/admin/users" in joined, joined[:120])
    finally:
        try:
            from app import db as _db

            _db.stop()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(TMP_DB, ignore_errors=True)

    out_dir = REPO / "docs" / "报告素材" / "E6-permissions"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = [
        "# E6 权限感知的检索与展示",
        "",
        "- 脚本：`scripts/test_permissions.py`（数据库副本，跑完删除）",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "",
        "| # | 用例 | 结果 | 备注 |",
        "| --- | --- | --- | --- |",
    ]
    for i, (name, ok, detail) in enumerate(RESULTS, 1):
        md.append("| %d | %s | %s | %s |" % (i, name, "PASS" if ok else "**FAIL**", detail.replace("|", "/")))
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    md += ["", "**合计：%d 项，%d 通过，%d 失败。**" % (len(RESULTS), passed, len(RESULTS) - passed), ""]
    (out_dir / "permissions-test.md").write_text("\n".join(md), encoding="utf-8")

    failed = [r for r in RESULTS if not r[1]]
    print("\n==== 汇总：%d 项，%d 通过，%d 失败 ====" % (len(RESULTS), passed, len(failed)))
    for name, _, detail in failed:
        print("  FAIL:", name, "|", detail)
    print("证据写入：", out_dir / "permissions-test.md")
    return 0 if not failed else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
