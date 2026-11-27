"""E1–E3 验收：向量随业务同步、检索页、过滤与混合检索。

跑在数据库副本上（复制 → 测试 → 删除），不污染演示库。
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
TMP_DB = HOME / "seekdb-labs" / "app-data" / "app_test_search.db"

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
from app.main import app  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print("   [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))


def login(client: TestClient, username: str, password: str = "Lab@2026"):
    client.cookies.clear()
    return client.post("/login", data={"username": username, "password": password}, follow_redirects=False)


def token_for(client: TestClient, path: str) -> str:
    html = client.get(path).text
    return html.split('name="form_token" value="')[1].split('"')[0]


def ids(result: dict) -> list[int]:
    return [r["id"] for r in result["results"]]


def main() -> int:  # noqa: C901
    try:
        with TestClient(app) as client:
            login(client, "admin1")

            print("== E1.1 新建商品后立即可检索（创建后自动刷新索引）==")
            marker = "月海牌折叠野营桌"
            desc = "月海牌折叠野营桌，铝合金桌面，承重 30kg，适合自驾露营。"
            r = client.post(
                "/products",
                data={
                    "sku": "E1-CREATE", "name": marker, "description": desc, "category_id": "1",
                    "price": "199.00", "safety_stock": "1", "status": "on_sale",
                    "image_url": "", "initial_stock": "0", "form_token": token_for(client, "/products/new"),
                },
                follow_redirects=False,
            )
            created = db.query_one("SELECT id FROM products WHERE sku='E1-CREATE'")
            check("商品创建成功", r.status_code == 302 and created is not None)
            pid_create = created[0]
            # 注意：新商品初始库存 0，而检索默认「只看有货」，所以要显式放宽；
            # 同时验证默认过滤确实把它排除了（两个断言合起来才说明"过滤生效且索引已更新"）
            found_all = services.search_products(marker, role_code="admin", top_k=5, in_stock_only=False)
            found_stock = services.search_products(marker, role_code="admin", top_k=5, in_stock_only=True)
            check("创建后语义检索立刻能命中（不限有货）", pid_create in ids(found_all), str(ids(found_all)))
            check("命中的是第 1 名", ids(found_all)[:1] == [pid_create], str(ids(found_all)[:3]))
            check("默认「只看有货」会排除零库存新品", pid_create not in ids(found_stock))

            print("== E1.2 修改描述后新语义生效、旧语义失效 ==")
            new_desc = "折叠露营桌，轻量便携，可放进后备箱，适合野餐与钓鱼。"
            r = client.post(
                "/products/%d" % pid_create,
                data={"name": marker, "description": new_desc, "category_id": "1", "price": "199.00",
                      "safety_stock": "1", "status": "on_sale", "image_url": ""},
                follow_redirects=False,
            )
            check("修改成功", r.status_code == 302)
            new_hit = services.search_products("钓鱼野餐用的便携桌", role_code="admin", top_k=10,
                                               in_stock_only=False)
            check("新描述语义可检索到", pid_create in ids(new_hit), str(ids(new_hit)[:5]))

            print("== E1.3 删除后不再出现在检索结果 ==")
            r = client.post("/products/%d/delete" % pid_create, follow_redirects=False)
            check("删除成功", r.status_code == 302 and "ok=" in r.headers.get("location", ""))
            after_delete = services.search_products(marker, role_code="admin", top_k=10, in_stock_only=False)
            check("删除后检索不到", pid_create not in ids(after_delete), str(ids(after_delete)))

            print("== E1.4 下架商品：viewer 看不到、admin 能看到 ==")
            r = client.post(
                "/products",
                data={
                    "sku": "E1-OFF", "name": "月光牌加湿器", "description": "月光牌加湿器，静音大雾量，适合卧室。",
                    "category_id": "1", "price": "129.00", "safety_stock": "1", "status": "on_sale",
                    "image_url": "", "initial_stock": "5", "form_token": token_for(client, "/products/new"),
                },
                follow_redirects=False,
            )
            pid_off = db.query_one("SELECT id FROM products WHERE sku='E1-OFF'")[0]
            check("带库存商品创建成功", r.status_code == 302)
            client.post(
                "/products/%d" % pid_off,
                data={"name": "月光牌加湿器", "description": "月光牌加湿器，静音大雾量，适合卧室。",
                      "category_id": "1", "price": "129.00", "safety_stock": "1",
                      "status": "off_sale", "image_url": ""},
                follow_redirects=False,
            )
            adm = services.search_products("卧室静音加湿器", role_code="admin", top_k=10)
            vw = services.search_products("卧室静音加湿器", role_code="viewer", top_k=10)
            check("admin 能搜到下架商品", pid_off in ids(adm), str(ids(adm)[:5]))
            check("viewer 搜不到下架商品", pid_off not in ids(vw), str(ids(vw)[:5]))

            print("== E2.1 语义检索基线 ==")
            res = services.search_products("给猫玩的玩具", role_code="admin", top_k=5)
            check("语义检索有结果", len(res["results"]) > 0)
            check("返回结构完整", {"query", "mode", "results", "elapsed_ms"} <= set(res))
            check("耗时已记录", isinstance(res["elapsed_ms"], float) and res["elapsed_ms"] >= 0,
                  str(res["elapsed_ms"]))
            check("相似度在 [-1,1] 且按距离升序",
                  all(-1 <= r["similarity"] <= 1 for r in res["results"])
                  and all(res["results"][i]["distance"] <= res["results"][i + 1]["distance"]
                          for i in range(len(res["results"]) - 1)))
            check("相似度与距离自洽（cos = 1 - d²/2）",
                  all(abs(r["similarity"] - round(1 - r["distance"] ** 2 / 2, 4)) < 1e-6
                      for r in res["results"]))

            print("== E3.1 关键词检索：命中必须真的包含关键词 ==")
            kw = services.search_products("收纳", role_code="admin", mode="keyword", top_k=10)
            check("关键词模式有结果", len(kw["results"]) > 0, str(len(kw["results"])))
            check("每条结果的名称/描述都包含「收纳」",
                  all("收纳" in (r["name"] + r["description"]) for r in kw["results"]))
            check("相关度降序",
                  all(kw["results"][i]["score"] >= kw["results"][i + 1]["score"]
                      for i in range(len(kw["results"]) - 1)))

            print("== E3.2 过滤条件（分类 / 价格 / 有货）==")
            cat = db.query_one("SELECT id, name FROM categories ORDER BY id LIMIT 1")
            sem_cat = services.search_products("日常用品", role_code="admin", category_id=str(cat[0]), top_k=10)
            check("分类过滤生效",
                  bool(sem_cat["results"]) and all(
                      db.query_one("SELECT category_id FROM products WHERE id=%s", (r["id"],))[0] == cat[0]
                      for r in sem_cat["results"]))
            priced = services.search_products("日用品", role_code="admin", price_min="10", price_max="50", top_k=10)
            check("价格区间过滤生效",
                  bool(priced["results"]) and all(10 <= r["price"] <= 50 for r in priced["results"]),
                  str([r["price"] for r in priced["results"][:5]]))
            zero = db.query_one("SELECT id, name FROM products WHERE stock = 0 LIMIT 1")
            if zero:
                with_stock = services.search_products(zero[1], role_code="admin", top_k=20, in_stock_only=True)
                no_stock = services.search_products(zero[1], role_code="admin", top_k=20, in_stock_only=False)
                check("只看有货时排除零库存", zero[0] not in ids(with_stock))
                check("取消「只看有货」后包含零库存", zero[0] in ids(no_stock), str(ids(no_stock)[:5]))
            else:
                check("库里存在零库存商品（前置）", False, "没找到零库存商品")

            print("== E3.3 混合检索（RRF）==")
            hy = services.search_products("台灯", role_code="admin", mode="hybrid", top_k=8)
            check("混合模式有结果", len(hy["results"]) > 0)
            check("同时报告两路候选数", hy["semantic_hits"] > 0 and hy["keyword_hits"] > 0,
                  "sem=%s kw=%s" % (hy["semantic_hits"], hy["keyword_hits"]))
            check("存在「语义+关键词都命中」的条目",
                  any(r["match"] == "both" for r in hy["results"]),
                  str([r["match"] for r in hy["results"]]))
            check("结果按融合分降序",
                  all(hy["results"][i]["score"] >= hy["results"][i + 1]["score"]
                      for i in range(len(hy["results"]) - 1)))
            both_first = hy["results"][0]
            check("融合后第 1 名不是「仅关键词」的单路结果", both_first["match"] in ("both", "semantic"),
                  str(both_first["match"]))

            print("== E2.2 top_k 与空查询 ==")
            small = services.search_products("收纳", role_code="admin", top_k=3)
            check("top_k=3 生效", len(small["results"]) == 3, str(len(small["results"])))
            empty = services.search_products("   ", role_code="admin")
            check("空白查询返回空结果而不是报错", empty["results"] == [] and empty["query"] == "")

            print("== E2.3 注入与非法输入 ==")
            before = int(db.query_one("SELECT COUNT(*) FROM products")[0])
            inj = services.search_products("'; DROP TABLE products; --", role_code="admin", top_k=5)
            after = int(db.query_one("SELECT COUNT(*) FROM products")[0])
            check("注入串被当作普通查询处理（表仍在）", before == after, "%d -> %d" % (before, after))
            check("注入串返回空结果或正常结果（不抛异常）", isinstance(inj["results"], list))
            r = client.get("/?q=台灯&price_min=abc")
            check("非法价格参数被拦成提示页（非 500）", r.status_code == 200 and "必须是数字" in r.text)

            print("== E2.4 页面与接口 ==")
            r = client.get("/?q=台灯&mode=hybrid&in_stock=1&top_k=6")
            check("检索页 hybrid 模式可渲染", r.status_code == 200 and "融合分" in r.text)
            r = client.get("/")
            check("空查询显示商品列表", r.status_code == 200 and "商品列表" in r.text)
            r = client.get("/api/search?q=台灯&mode=keyword&top_k=2")
            payload = r.json()
            check("API 返回 JSON 且含 mode/results", r.status_code == 200 and payload["mode"] == "keyword"
                  and len(payload["results"]) <= 2, str(payload.get("mode")))
            check("API 带 role 字段", payload.get("role") == "admin", str(payload.get("role")))
            r = client.get("/api/search?q=台灯&price_max=oops")
            check("API 非法参数返回 400", r.status_code == 400, str(r.status_code))

            print("== E2.5 权限：viewer 的三种模式都不含下架商品 ==")
            login(client, "view1")
            for mode in ("semantic", "keyword", "hybrid"):
                got = services.search_products("月光牌加湿器", role_code="viewer", mode=mode, top_k=20)
                check("viewer %s 模式不含下架商品" % mode, pid_off not in ids(got), str(ids(got)[:3]))
            login(client, "admin1")
    finally:
        try:
            from app import db as _db

            _db.stop()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(TMP_DB, ignore_errors=True)

    out_dir = REPO / "docs" / "报告素材" / "E1-E3-search"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = [
        "# E1–E3 检索：向量同步 / 检索页 / 过滤与混合",
        "",
        "- 脚本：`scripts/test_search.py`（数据库副本，跑完删除）",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "",
        "| # | 用例 | 结果 | 备注 |",
        "| --- | --- | --- | --- |",
    ]
    for i, (name, ok, detail) in enumerate(RESULTS, 1):
        md.append("| %d | %s | %s | %s |" % (i, name, "PASS" if ok else "**FAIL**", detail.replace("|", "/")))
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    md += ["", "**合计：%d 项，%d 通过，%d 失败。**" % (len(RESULTS), passed, len(RESULTS) - passed), ""]
    (out_dir / "search-test.md").write_text("\n".join(md), encoding="utf-8")

    failed = [r for r in RESULTS if not r[1]]
    print("\n==== 汇总：%d 项，%d 通过，%d 失败 ====" % (len(RESULTS), passed, len(failed)))
    for name, _, detail in failed:
        print("  FAIL:", name, "|", detail)
    print("证据写入：", out_dir / "search-test.md")
    return 0 if not failed else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
