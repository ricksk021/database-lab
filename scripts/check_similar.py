"""E4 证据：相似商品推荐的实际效果（抽样展示 + 权限差异）。

选 4 个有代表性的商品，各列出向量近邻 Top-5，写入 docs/报告素材/E4-similar/。
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

REPO = Path("/mnt/f/db-lab")
sys.path.insert(0, str(REPO))

from app import db, services  # noqa: E402
from app.config import settings  # noqa: E402

SAMPLES = ("LT-001", "PT-012", "ST-001", "HA-002")


def main() -> int:
    db.start(settings.data_dir, settings.db_name)
    lines = [
        "# E4 相似商品推荐：抽样证据",
        "",
        "- 脚本：`scripts/check_similar.py`",
        "- 时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "- 做法：读取该商品已存的 512 维向量作为查询向量，`ORDER BY l2_distance(...) APPROXIMATE` 取近邻，排除自己",
        "- 相似度换算：归一化向量下 `cos = 1 - d²/2`",
        "",
    ]
    for sku in SAMPLES:
        row = db.query_one("SELECT id, name FROM products WHERE sku = %s", (sku,))
        if row is None:
            continue
        product_id, name = row[0], row[1]
        admin_view = services.similar_products(product_id, role_code="admin", top_k=5)
        viewer_view = services.similar_products(product_id, role_code="viewer", top_k=5)
        lines += ["## %s %s" % (sku, name), "", "| # | 相似商品 | 分类 | 相似度 | 距离 |", "| --- | --- | --- | --- | --- |"]
        for index, item in enumerate(admin_view["results"], 1):
            lines.append("| %d | %s | %s | %.1f%% | %.4f |" % (
                index, item["name"], item["category"], item["similarity"] * 100, item["distance"]))
        hidden = [i for i in admin_view["results"] if i["id"] not in {v["id"] for v in viewer_view["results"]}]
        lines += ["", "- viewer 可见 %d 条；被权限过滤掉 %d 条%s" % (
            len(viewer_view["results"]), len(hidden),
            "（" + "、".join(i["name"] for i in hidden) + "）" if hidden else ""), ""]
        print("%-8s %-16s 推荐 Top-3: %s" % (
            sku, name, " / ".join(i["name"] for i in admin_view["results"][:3])))
    db.stop()

    out_dir = REPO / "docs" / "报告素材" / "E4-similar"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "similar-examples.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n证据写入：", out_dir / "similar-examples.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
