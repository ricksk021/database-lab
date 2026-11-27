"""库存变更的唯一实现。

为什么单独抽出来：
  种子脚本（`scripts/init_app_db.py`）与业务代码（入库/出库确认）都必须走同一套库存变更逻辑，
  否则很容易出现"某处改了 stock 却没写流水"的漏洞。这里把它固定成唯一入口。

约定：
  - 用条件 UPDATE（`stock + delta >= 0`）保证并发安全，等价于行锁但更可移植；
  - 每次变更写一条不可变的 `stock_movements`（含 qty_after，便于按时间对账）；
  - **调用方负责事务**：本函数不 commit，失败时抛异常由上层回滚。
"""

from __future__ import annotations

from datetime import datetime


class InsufficientStock(Exception):
    """库存不足（业务异常，上层转成用户可读提示）。"""

    def __init__(self, product_id: int, current: int, need: int):
        self.product_id = product_id
        self.current = current
        self.need = need
        super().__init__("库存不足：商品 %s 现有 %s，需要 %s" % (product_id, current, need))


def apply_movement(
    cur,
    *,
    product_id: int,
    movement_type: str,
    delta: int,
    ref_type: str,
    ref_id: int | None,
    operator_id: int,
    remark: str = "",
    created_at: datetime | None = None,
) -> int:
    """原子地改库存并写流水，返回变更后的库存。"""
    if delta == 0:
        raise ValueError("变动数量不能为 0")

    cur.execute(
        "UPDATE products SET stock = stock + %s WHERE id = %s AND stock + %s >= 0",
        (delta, product_id, delta),
    )
    if cur.rowcount == 0:
        cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
        row = cur.fetchone()
        if row is None:
            raise LookupError("商品不存在：id=%s" % product_id)
        raise InsufficientStock(product_id, int(row[0]), -delta)

    cur.execute("SELECT stock FROM products WHERE id = %s", (product_id,))
    after = int(cur.fetchone()[0])

    if created_at is None:
        cur.execute(
            "INSERT INTO stock_movements "
            "(product_id, movement_type, qty_delta, qty_after, ref_type, ref_id, operator_id, remark) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (product_id, movement_type, delta, after, ref_type, ref_id, operator_id, remark),
        )
    else:
        cur.execute(
            "INSERT INTO stock_movements "
            "(product_id, movement_type, qty_delta, qty_after, ref_type, ref_id, operator_id, remark, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (product_id, movement_type, delta, after, ref_type, ref_id, operator_id, remark, created_at),
        )
    return after
