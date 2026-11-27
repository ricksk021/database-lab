"""演示前置自检（G3）：上台前 30 秒确认环境可用。

检查项都是"演示会用到的东西"：库能打开、数据量对、账号能登、模型有维度、
索引已预热、三个示例查询的 Top-1 符合预期、低库存与非授权访问都还在。

用法：
    ~/seekdb-labs/app/.venv/bin/python /mnt/f/db-lab/scripts/demo_preflight.py
退出码 0 表示可以开始演示，非 0 表示有问题（逐条打印）。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

from app import db, services  # noqa: E402
from app.auth import authenticate  # noqa: E402
from app.config import settings  # noqa: E402
from app.embedding import dimension, get_model  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, ok, detail))
    print("  [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    print("== 1. 数据 ==")
    counts = {t: int(db.query_one("SELECT COUNT(*) FROM %s" % t)[0])
              for t in ("products", "categories", "suppliers", "stock_in_orders", "stock_out_orders")}
    check("商品 200 条", counts["products"] == 200, str(counts["products"]))
    check("分类 12 / 供应商 12", counts["categories"] == 12 and counts["suppliers"] == 12,
          "%s/%s" % (counts["categories"], counts["suppliers"]))
    check("入库单 35 / 出库单 30",
          counts["stock_in_orders"] == 35 and counts["stock_out_orders"] == 30,
          "%s/%s" % (counts["stock_in_orders"], counts["stock_out_orders"]))
    low = int(db.query_one(
        "SELECT COUNT(*) FROM products WHERE stock <= safety_stock AND status='on_sale'")[0])
    check("存在低库存商品（看板要演示）", low > 0, "%d 条" % low)
    off = int(db.query_one("SELECT COUNT(*) FROM products WHERE status='off_sale'")[0])
    check("存在下架商品（权限演示要用）", off > 0, "%d 条" % off)
    mismatch = int(db.query_one(
        "SELECT COUNT(*) FROM (SELECT p.id FROM products p LEFT JOIN stock_movements m "
        "ON m.product_id=p.id GROUP BY p.id, p.stock HAVING p.stock <> COALESCE(SUM(m.qty_delta),0)) t")[0])
    check("库存恒等式成立", mismatch == 0, "不一致 %d" % mismatch)

    print("== 2. 账号 ==")
    for name, role in (("admin1", "admin"), ("op1", "operator"), ("view1", "viewer")):
        user = authenticate(name, "Lab@2026")
        check("账号 %s 可登录且角色正确" % name, user is not None and user.role_code == role,
              user.role_code if user else "登录失败")

    print("== 3. 模型与索引 ==")
    get_model()
    check("BGE 模型维度 512", dimension() == 512, str(dimension()))
    ok, elapsed = services.refresh_vector_index()
    check("向量索引可刷新（预热）", ok, "%.2fs" % elapsed)

    print("== 4. 示例查询 Top-1 ==")
    for query, expect in (
        ("给猫玩的玩具", "宠物"),
        ("夏天宿舍太热想降温", "小家电"),
        ("厨房空间小想省地方的收纳", "厨房用具"),
    ):
        result = services.search_products(query, role_code="admin", top_k=3)
        top = result["results"][0] if result["results"] else None
        check("「%s」Top-1 属类目「%s」" % (query, expect),
              bool(top) and top["category"] == expect,
              "%s / %s（%.0f ms）" % (top["name"], top["category"], result["elapsed_ms"]) if top else "无结果")

    print("== 5. 权限负向用例 ==")
    viewer = services.search_products("鼠标", role_code="viewer", top_k=50)
    check("viewer 检索结果全部在售",
          all(r["status"] == "on_sale" for r in viewer["results"]))
    check("viewer 结果不含精确库存", all("stock" not in r for r in viewer["results"]))

    db.stop()
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    failed = [c for c in CHECKS if not c[1]]
    print("\n==== 自检：%d 项，%d 通过，%d 失败 ====" % (len(CHECKS), passed, len(failed)))
    if failed:
        print("未通过项：")
        for name, _, detail in failed:
            print("  -", name, detail)
        print("\n建议先运行：scripts/init_app_db.py --reset")
        return 1
    print("环境就绪，可以开始演示。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
