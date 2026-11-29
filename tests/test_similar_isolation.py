"""E6 回归：相似商品接口的行级隔离（下架商品对 viewer 等同于不存在）。

缺陷背景：`/api/products/{id}/similar` 原来只过滤**结果集**（viewer 只看到在售的近邻），
却没有校验**源商品**本身是否可见。于是 viewer 传一个下架商品 id，能拿到 200 和该商品的
名称（在响应体的 `source` 字段里），绕过 `product_detail` 的 404。

修复在 `app/services.py::similar_products`：校验放在服务层（该函数本就接收 role_code，
且 `product_detail` 的同类校验也在这里），任何调用方都逃不掉；提示与"商品不存在"完全
相同，不额外暴露"该 id 存在但已下架"。
"""

from __future__ import annotations

from app import db


def _off_sale() -> tuple[int, str]:
    row = db.query_one(
        "SELECT id, name FROM products WHERE status='off_sale' ORDER BY id LIMIT 1"
    )
    assert row is not None, "种子数据里应存在下架商品"
    return int(row[0]), row[1]


def _on_sale() -> int:
    row = db.query_one(
        "SELECT id FROM products WHERE status='on_sale' AND stock > 0 ORDER BY id LIMIT 1"
    )
    assert row is not None
    return int(row[0])


def test_viewer_cannot_read_off_sale_similar(as_viewer):
    """viewer 查下架商品的相似推荐 → 404，且响应里不带出商品名。"""
    pid, name = _off_sale()
    resp = as_viewer.get("/api/products/%d/similar" % pid, follow_redirects=False)
    assert resp.status_code == 404, "viewer 能查询下架商品的相似推荐：%s" % resp.text[:200]
    assert "error" in resp.json()
    assert name not in resp.text


def test_viewer_error_does_not_reveal_existence(as_viewer):
    """"已下架"与"不存在"必须给同一条提示，否则等于一个存在性预言机。"""
    pid, _ = _off_sale()
    msg_off = as_viewer.get("/api/products/%d/similar" % pid).json()["error"]
    msg_missing = as_viewer.get("/api/products/999999/similar").json()["error"]
    assert msg_off == msg_missing, (msg_off, msg_missing)


def test_operator_can_still_read_off_sale_similar(as_operator):
    """修复不能误伤：operator 按下架商品做相似推荐仍应 200。"""
    pid, _ = _off_sale()
    resp = as_operator.get("/api/products/%d/similar" % pid, follow_redirects=False)
    assert resp.status_code == 200, resp.text[:200]
    assert resp.json()["source"]["id"] == pid


def test_viewer_on_sale_similar_still_works(as_viewer):
    """修复不能误伤：viewer 查在售商品仍正常返回近邻。"""
    pid = _on_sale()
    resp = as_viewer.get("/api/products/%d/similar" % pid, follow_redirects=False)
    assert resp.status_code == 200, resp.text[:200]
    assert resp.json()["results"]
