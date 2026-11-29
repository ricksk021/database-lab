"""业务服务层：商品/分类/供应商的 CRUD 与入库单事务。

设计原则：
  1. **校验在服务端**：所有输入在这里检查，路由层只负责解析表单；
  2. **异常可读**：把数据库错误（唯一冲突 1062 / 外键 1451/1452 / CHECK 3819）翻译成中文业务异常；
  3. **事务边界清晰**：多步骤操作（新建商品带初始库存、入库单确认）全部在一个事务里，
     任何一步失败都整体回滚 —— 这是本项目要演示的"事务一致性"。
"""

from __future__ import annotations

import logging
import os
import time
from datetime import date, datetime, timedelta
from decimal import Decimal

import pymysql

from . import db
from .embedding import encode_passages, encode_query
from .inventory import InsufficientStock, apply_movement

logger = logging.getLogger(__name__)


class BusinessError(Exception):
    """业务异常：message 可以直接展示给用户。"""


# --------------------------------------------------------------------------- #
# 向量索引刷新（唯一入口）
# --------------------------------------------------------------------------- #
def refresh_vector_index() -> tuple[bool, float]:
    """刷新向量索引，返回 (是否成功, 耗时秒)。

    **失败不抛异常**：调用它的时候业务数据已经提交了，如果因为刷新失败而抛错，
    用户会看到"保存失败"——但商品其实已经改好了，属于误导。
    这里只记警告并由上层给出"检索可能短暂滞后"的提示。

    设置环境变量 DBLAB_SKIP_INDEX_REFRESH=1 可跳过（批量导入/压测时用）。
    """
    if os.environ.get("DBLAB_SKIP_INDEX_REFRESH"):
        logger.info("skip vector index refresh (DBLAB_SKIP_INDEX_REFRESH set)")
        return False, 0.0
    start = time.perf_counter()
    try:
        db.execute("CALL dbms_index_manager.REFRESH()")
    except Exception as exc:  # noqa: BLE001
        elapsed = time.perf_counter() - start
        logger.warning("vector index refresh failed after %.2fs: %r", elapsed, exc)
        return False, elapsed
    elapsed = time.perf_counter() - start
    logger.info("vector index refreshed in %.2fs", elapsed)
    return True, elapsed


def warm_up_vector_index() -> float:
    """启动预热：把"首次刷新"的冷启动开销挪到服务启动阶段（实测冷启动可明显慢于预热后）。"""
    ok, elapsed = refresh_vector_index()
    return elapsed if ok else -elapsed


# --------------------------------------------------------------------------- #
# 公共工具
# --------------------------------------------------------------------------- #
def _translate(exc: Exception, *, what: str) -> BusinessError:
    """把数据库异常翻译成用户能看懂的话。"""
    if isinstance(exc, pymysql.err.IntegrityError):
        errno = exc.args[0] if exc.args else None
        if errno == 1062:
            return BusinessError("%s已存在（唯一约束冲突）" % what)
        if errno == 1451:
            return BusinessError("%s已被其他数据引用，不能删除" % what)
        if errno == 1452:
            return BusinessError("%s引用了不存在的数据" % what)
        return BusinessError("%s数据不合法：%s" % (what, exc.args[1] if len(exc.args) > 1 else ""))
    if isinstance(exc, pymysql.err.OperationalError):
        errno = exc.args[0] if exc.args else None
        if errno == 3819:
            return BusinessError("%s违反业务约束（如价格为负、数量为 0、库存不足）" % what)
    return BusinessError("%s失败：%s" % (what, exc))


def _text(value: str | None, *, field: str, max_len: int, required: bool = True) -> str:
    text = (value or "").strip()
    if required and not text:
        raise BusinessError("%s不能为空" % field)
    if len(text) > max_len:
        raise BusinessError("%s不能超过 %d 个字符" % (field, max_len))
    return text


def _money(value: str | float | Decimal, *, field: str) -> Decimal:
    try:
        amount = Decimal(str(value).strip())
    except Exception:  # noqa: BLE001
        raise BusinessError("%s必须是数字" % field)
    if amount < 0:
        raise BusinessError("%s不能为负数" % field)
    if amount > Decimal("99999999.99"):
        raise BusinessError("%s超出允许范围" % field)
    return amount.quantize(Decimal("0.01"))


def _int(value: str | int, *, field: str, minimum: int = 0) -> int:
    try:
        number = int(str(value).strip())
    except Exception:  # noqa: BLE001
        raise BusinessError("%s必须是整数" % field)
    if number < minimum:
        raise BusinessError("%s不能小于 %d" % (field, minimum))
    return number


# --------------------------------------------------------------------------- #
# 分类
# --------------------------------------------------------------------------- #
def list_categories() -> list[dict]:
    rows = db.query_all(
        "SELECT c.id, c.name, c.description, c.sort_order, COUNT(p.id) AS product_count "
        "FROM categories c LEFT JOIN products p ON p.category_id = c.id "
        "GROUP BY c.id, c.name, c.description, c.sort_order ORDER BY c.sort_order, c.id"
    )
    return [
        {"id": r[0], "name": r[1], "description": r[2], "sort_order": r[3], "product_count": r[4]}
        for r in rows
    ]


def create_category(name: str, description: str = "", sort_order: str = "0") -> int:
    name = _text(name, field="分类名称", max_len=40)
    order = _int(sort_order or 0, field="排序值")
    try:
        db.execute(
            "INSERT INTO categories (name, description, sort_order) VALUES (%s,%s,%s)",
            (name, description.strip()[:255], order),
        )
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="分类「%s」" % name)
    row = db.query_one("SELECT id FROM categories WHERE name = %s", (name,))
    return int(row[0])


def delete_category(category_id: int) -> None:
    try:
        db.execute("DELETE FROM categories WHERE id = %s", (category_id,))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="分类")


# --------------------------------------------------------------------------- #
# 供应商
# --------------------------------------------------------------------------- #
def list_suppliers(*, with_cost: bool) -> list[dict]:
    """with_cost=False 时不查询任何成本字段（列级隔离：operator/viewer 看不到供货价）。"""
    rows = db.query_all(
        "SELECT s.id, s.code, s.name, s.contact_name, s.phone, s.address, s.status, "
        "       COUNT(ps.id) AS product_count "
        "FROM suppliers s LEFT JOIN product_suppliers ps ON ps.supplier_id = s.id "
        "GROUP BY s.id, s.code, s.name, s.contact_name, s.phone, s.address, s.status "
        "ORDER BY s.id"
    )
    out = [
        {
            "id": r[0], "code": r[1], "name": r[2], "contact_name": r[3],
            "phone": r[4], "address": r[5], "status": r[6], "product_count": r[7],
        }
        for r in rows
    ]
    if with_cost:
        costs = db.query_all(
            "SELECT supplier_id, MIN(supply_price), AVG(supply_price), COUNT(*) "
            "FROM product_suppliers GROUP BY supplier_id"
        )
        cost_map = {c[0]: {"min": float(c[1]), "avg": round(float(c[2]), 2), "links": c[3]} for c in costs}
        for item in out:
            item["cost"] = cost_map.get(item["id"])
    return out


def create_supplier(code: str, name: str, contact_name: str = "", phone: str = "", address: str = "") -> int:
    code = _text(code, field="供应商编码", max_len=20)
    name = _text(name, field="供应商名称", max_len=80)
    try:
        db.execute(
            "INSERT INTO suppliers (code, name, contact_name, phone, address) VALUES (%s,%s,%s,%s,%s)",
            (code, name, contact_name.strip()[:40], phone.strip()[:30], address.strip()[:200]),
        )
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="供应商「%s」" % name)
    row = db.query_one("SELECT id FROM suppliers WHERE code = %s", (code,))
    return int(row[0])


def delete_supplier(supplier_id: int) -> None:
    try:
        db.execute("DELETE FROM suppliers WHERE id = %s", (supplier_id,))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="供应商")


# --------------------------------------------------------------------------- #
# 商品
# --------------------------------------------------------------------------- #
def list_products() -> list[dict]:
    rows = db.query_all(
        "SELECT p.id, p.sku, p.name, p.description, p.category_id, c.name, p.price, p.stock, "
        "       p.safety_stock, p.status, p.image_url "
        "FROM products p JOIN categories c ON c.id = p.category_id ORDER BY p.id"
    )
    return [
        {
            "id": r[0], "sku": r[1], "name": r[2], "description": r[3], "category_id": r[4],
            "category": r[5], "price": float(r[6]), "stock": r[7], "safety_stock": r[8],
            "status": r[9], "image_url": r[10],
        }
        for r in rows
    ]


def get_product(product_id: int) -> dict | None:
    row = db.query_one(
        "SELECT id, sku, name, description, category_id, price, stock, safety_stock, status, image_url "
        "FROM products WHERE id = %s",
        (product_id,),
    )
    if not row:
        return None
    return {
        "id": row[0], "sku": row[1], "name": row[2], "description": row[3], "category_id": row[4],
        "price": float(row[5]), "stock": row[6], "safety_stock": row[7], "status": row[8],
        "image_url": row[9],
    }


def create_product(
    *,
    sku: str,
    name: str,
    description: str,
    category_id: str,
    price: str,
    safety_stock: str = "10",
    status: str = "on_sale",
    image_url: str = "",
    initial_stock: str = "0",
    operator_id: int,
) -> int:
    """新建商品：商品行 + 语义向量 + 期初库存流水，同一个事务。"""
    sku = _text(sku, field="SKU", max_len=32)
    name = _text(name, field="商品名称", max_len=120)
    description = _text(description, field="商品描述", max_len=2000)
    category_id_i = _int(category_id, field="分类", minimum=1)
    price_d = _money(price, field="销售单价")
    safety = _int(safety_stock or 0, field="安全库存")
    stock = _int(initial_stock or 0, field="初始库存")
    if status not in ("on_sale", "off_sale"):
        raise BusinessError("销售状态不合法")
    if db.query_one("SELECT id FROM categories WHERE id = %s", (category_id_i,)) is None:
        raise BusinessError("所选分类不存在")

    vector = db.vector_literal(encode_passages([name + "。" + description])[0])
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO products (sku, name, description, category_id, price, stock, "
                    "safety_stock, status, image_url, embedding) VALUES (%s,%s,%s,%s,%s,0,%s,%s,%s,%s)",
                    (sku, name, description, category_id_i, price_d, safety, status,
                     image_url.strip()[:255], vector),
                )
                product_id = cur.lastrowid
                if stock > 0:
                    apply_movement(
                        cur, product_id=product_id, movement_type="adjust", delta=stock,
                        ref_type="manual", ref_id=None, operator_id=operator_id,
                        remark="期初库存（新建商品）",
                    )
    except BusinessError:
        raise
    except InsufficientStock as exc:
        raise BusinessError(str(exc))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="商品「%s」" % name)
    # E1：新商品的向量也要立刻可检索（与"改描述后刷新"保持一致）
    refresh_vector_index()
    return int(product_id)


def update_product(
    product_id: int,
    *,
    name: str,
    description: str,
    category_id: str,
    price: str,
    safety_stock: str,
    status: str,
    image_url: str = "",
) -> bool:
    """修改商品；名称/描述变化时重算向量（与业务字段同一条 UPDATE）。

    返回"索引是否已刷新成功"：False 表示数据已提交但检索索引可能短暂滞后，
    调用方应给用户一句软提示，而不是报错（原因见 refresh_vector_index 的注释）。
    """
    current = get_product(product_id)
    if current is None:
        raise BusinessError("商品不存在")
    name = _text(name, field="商品名称", max_len=120)
    description = _text(description, field="商品描述", max_len=2000)
    category_id_i = _int(category_id, field="分类", minimum=1)
    price_d = _money(price, field="销售单价")
    safety = _int(safety_stock or 0, field="安全库存")
    if status not in ("on_sale", "off_sale"):
        raise BusinessError("销售状态不合法")

    changed = name != current["name"] or description != current["description"]
    vector = db.vector_literal(encode_passages([name + "。" + description])[0]) if changed else None
    try:
        if vector is None:
            db.execute(
                "UPDATE products SET name=%s, description=%s, category_id=%s, price=%s, "
                "safety_stock=%s, status=%s, image_url=%s WHERE id=%s",
                (name, description, category_id_i, price_d, safety, status,
                 image_url.strip()[:255], product_id),
            )
        else:
            db.execute(
                "UPDATE products SET name=%s, description=%s, category_id=%s, price=%s, "
                "safety_stock=%s, status=%s, image_url=%s, embedding=%s WHERE id=%s",
                (name, description, category_id_i, price_d, safety, status,
                 image_url.strip()[:255], vector, product_id),
            )
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="商品")

    if not changed:
        return True  # 没有改向量，不需要刷新
    # ASYNC 索引：写入后调一次刷新，让新向量立刻可检索（实测预热后 0.2~0.8s，见 docs/报告素材/M1-M3-index-latency）
    ok, _ = refresh_vector_index()
    return ok


def _gen_order_no(prefix: str) -> str:
    """单号：前缀 + 时间 + 4 位随机，避免同一秒内连续建单撞唯一键（踩过）。"""
    import secrets

    return "%s%s%s" % (prefix, datetime.now().strftime("%Y%m%d%H%M%S"), secrets.token_hex(2).upper())


def delete_product(product_id: int) -> None:
    try:
        db.execute("DELETE FROM products WHERE id = %s", (product_id,))
    except pymysql.err.IntegrityError as exc:
        if exc.args and exc.args[0] == 1451:
            raise BusinessError("该商品已被单据或库存流水引用，不能删除；请改为「下架」")
        raise _translate(exc, what="商品")
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="商品")
    # E1：让删除立刻反映到检索结果里（否则索引要等后台合并完才不再返回它）
    refresh_vector_index()


# --------------------------------------------------------------------------- #
# 入库单（D2）
# --------------------------------------------------------------------------- #
def list_in_orders(limit: int = 50) -> list[dict]:
    rows = db.query_all(
        "SELECT o.id, o.order_no, o.order_type, o.status, s.name, u.username, "
        "       o.total_amount, o.created_at, o.confirmed_at, "
        "       (SELECT COUNT(*) FROM stock_in_items i WHERE i.order_id = o.id) AS items "
        "FROM stock_in_orders o "
        "LEFT JOIN suppliers s ON s.id = o.supplier_id "
        "JOIN users u ON u.id = o.created_by "
        "ORDER BY o.created_at DESC, o.id DESC LIMIT %s",
        (limit,),
    )
    return [
        {
            "id": r[0], "order_no": r[1], "order_type": r[2], "status": r[3], "supplier": r[4],
            "created_by": r[5], "total_amount": float(r[6]), "created_at": r[7],
            "confirmed_at": r[8], "item_count": r[9],
        }
        for r in rows
    ]


def get_in_order(order_id: int) -> dict | None:
    row = db.query_one(
        "SELECT o.id, o.order_no, o.order_type, o.status, o.supplier_id, s.name, o.created_by, "
        "       o.confirmed_by, o.total_amount, o.remark, o.created_at, o.confirmed_at, o.source_out_order_id "
        "FROM stock_in_orders o LEFT JOIN suppliers s ON s.id = o.supplier_id WHERE o.id = %s",
        (order_id,),
    )
    if not row:
        return None
    items = db.query_all(
        "SELECT i.id, i.product_id, p.sku, p.name, i.qty, i.unit_price, i.amount "
        "FROM stock_in_items i JOIN products p ON p.id = i.product_id "
        "WHERE i.order_id = %s ORDER BY i.id",
        (order_id,),
    )
    return {
        "id": row[0], "order_no": row[1], "order_type": row[2], "status": row[3],
        "supplier_id": row[4], "supplier": row[5], "created_by": row[6], "confirmed_by": row[7],
        "total_amount": float(row[8]), "remark": row[9], "created_at": row[10], "confirmed_at": row[11],
        "source_out_order_id": row[12],
        "lines": [
            {"id": i[0], "product_id": i[1], "sku": i[2], "name": i[3],
             "qty": i[4], "unit_price": float(i[5]), "amount": float(i[6])}
            for i in items
        ],
    }


def create_in_order(
    *, supplier_id: str, remark: str, items: list[dict], operator_id: int
) -> int:
    """创建采购入库单（草稿）：只写单据与明细，**不动库存**。"""
    supplier_id_i = _int(supplier_id, field="供应商", minimum=1)
    if db.query_one("SELECT id FROM suppliers WHERE id = %s", (supplier_id_i,)) is None:
        raise BusinessError("所选供应商不存在")

    cleaned: list[tuple[int, int, Decimal]] = []
    seen: set[int] = set()
    for raw in items:
        product_id = (raw.get("product_id") or "").strip()
        qty = (raw.get("qty") or "").strip()
        price = (raw.get("unit_price") or "").strip()
        if not product_id and not qty and not price:
            continue  # 空行忽略
        product_id_i = _int(product_id, field="商品", minimum=1)
        qty_i = _int(qty, field="入库数量", minimum=1)
        price_d = _money(price, field="采购单价")
        if product_id_i in seen:
            raise BusinessError("同一张单里同一商品只能出现一次")
        seen.add(product_id_i)
        if db.query_one("SELECT id FROM products WHERE id = %s", (product_id_i,)) is None:
            raise BusinessError("商品 id=%s 不存在" % product_id_i)
        cleaned.append((product_id_i, qty_i, price_d))
    if not cleaned:
        raise BusinessError("入库单至少要有一行有效明细")

    order_no = _gen_order_no("IN")
    total = sum(price * qty for _, qty, price in cleaned)
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stock_in_orders (order_no, order_type, supplier_id, created_by, status, "
                    "total_amount, remark) VALUES (%s,'purchase',%s,%s,'draft',%s,%s)",
                    (order_no, supplier_id_i, operator_id, total, remark.strip()[:255]),
                )
                order_id = cur.lastrowid
                cur.executemany(
                    "INSERT INTO stock_in_items (order_id, product_id, qty, unit_price, amount) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    [(order_id, pid, qty, price, (price * qty).quantize(Decimal("0.01")))
                     for pid, qty, price in cleaned],
                )
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="入库单")
    return int(order_id)


def confirm_in_order(order_id: int, operator_id: int) -> None:
    """确认入库单：状态机 draft→confirmed + 库存增加 + 流水 + 金额核对，全部一个事务。"""
    order = get_in_order(order_id)
    if order is None:
        raise BusinessError("入库单不存在")
    if order["status"] == "confirmed":
        raise BusinessError("该入库单已确认，不能重复确认")
    if order["status"] != "draft":
        raise BusinessError("只有草稿状态的单据可以确认（当前：%s）" % order["status"])
    if not order["lines"]:
        raise BusinessError("单据没有明细，不能确认")

    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                # 先改状态，避免并发重复确认（条件更新，rowcount 判定）
                cur.execute(
                    "UPDATE stock_in_orders SET status='confirmed', confirmed_by=%s, confirmed_at=NOW() "
                    "WHERE id=%s AND status='draft'",
                    (operator_id, order_id),
                )
                if cur.rowcount == 0:
                    raise BusinessError("单据状态已变化，可能已被他人确认")
                mv_type = "return_in" if order["order_type"] == "return_in" else "purchase_in"
                mv_label = "退货入库" if mv_type == "return_in" else "采购入库"
                for item in order["lines"]:
                    apply_movement(
                        cur,
                        product_id=item["product_id"],
                        movement_type=mv_type,
                        delta=item["qty"],
                        ref_type="stock_in",
                        ref_id=order_id,
                        operator_id=operator_id,
                        remark="%s %s" % (mv_label, order["order_no"]),
                    )
                # 金额与明细核对（防止历史数据不一致）
                cur.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM stock_in_items WHERE order_id = %s", (order_id,)
                )
                items_total = cur.fetchone()[0]
                if abs(Decimal(str(items_total)) - Decimal(str(order["total_amount"]))) > Decimal("0.01"):
                    raise BusinessError("单据金额与明细合计不一致，已阻止确认")
    except BusinessError:
        raise
    except InsufficientStock as exc:
        raise BusinessError(str(exc))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="确认入库单")


def cancel_in_order(order_id: int, operator_id: int) -> None:
    """作废草稿入库单（已确认的单据不允许作废，避免与流水对不上）。"""
    order = get_in_order(order_id)
    if order is None:
        raise BusinessError("入库单不存在")
    if order["status"] != "draft":
        raise BusinessError("只有草稿状态的单据可以作废")
    db.execute("UPDATE stock_in_orders SET status='cancelled' WHERE id=%s AND status='draft'", (order_id,))


def delete_in_order(order_id: int) -> None:
    """删除草稿入库单（明细通过 ON DELETE CASCADE 一起删除）。"""
    order = get_in_order(order_id)
    if order is None:
        raise BusinessError("入库单不存在")
    if order["status"] != "draft":
        raise BusinessError("只有草稿状态的单据可以删除；已确认的单据请作废或冲销")
    try:
        db.execute("DELETE FROM stock_in_orders WHERE id=%s", (order_id,))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="入库单")


# --------------------------------------------------------------------------- #
# 出库单（D3）：销售出库 / 领料出库
# --------------------------------------------------------------------------- #
def list_out_orders(limit: int = 50) -> list[dict]:
    rows = db.query_all(
        "SELECT o.id, o.order_no, o.order_type, o.status, o.customer_name, u.username, "
        "       o.total_amount, o.created_at, o.confirmed_at, "
        "       (SELECT COUNT(*) FROM stock_out_items i WHERE i.order_id = o.id) AS items "
        "FROM stock_out_orders o JOIN users u ON u.id = o.created_by "
        "ORDER BY o.created_at DESC, o.id DESC LIMIT %s",
        (limit,),
    )
    return [
        {
            "id": r[0], "order_no": r[1], "order_type": r[2], "status": r[3], "customer": r[4],
            "created_by": r[5], "total_amount": float(r[6]), "created_at": r[7],
            "confirmed_at": r[8], "item_count": r[9],
        }
        for r in rows
    ]


def get_out_order(order_id: int) -> dict | None:
    row = db.query_one(
        "SELECT o.id, o.order_no, o.order_type, o.status, o.customer_name, o.created_by, "
        "       o.confirmed_by, o.total_amount, o.remark, o.created_at, o.confirmed_at "
        "FROM stock_out_orders o WHERE o.id = %s",
        (order_id,),
    )
    if not row:
        return None
    items = db.query_all(
        "SELECT i.id, i.product_id, p.sku, p.name, i.qty, i.unit_price, i.amount, p.stock "
        "FROM stock_out_items i JOIN products p ON p.id = i.product_id "
        "WHERE i.order_id = %s ORDER BY i.id",
        (order_id,),
    )
    return {
        "id": row[0], "order_no": row[1], "order_type": row[2], "status": row[3],
        "customer_name": row[4], "created_by": row[5], "confirmed_by": row[6],
        "total_amount": float(row[7]), "remark": row[8], "created_at": row[9], "confirmed_at": row[10],
        "lines": [
            {"id": i[0], "product_id": i[1], "sku": i[2], "name": i[3], "qty": i[4],
             "unit_price": float(i[5]), "amount": float(i[6]), "current_stock": i[7]}
            for i in items
        ],
    }


def create_out_order(
    *, order_type: str, customer_name: str, remark: str, items: list[dict], operator_id: int
) -> int:
    """创建出库单（草稿）：校验数量与单价，**不动库存**；单价留空时取商品当前售价。"""
    if order_type not in ("sale", "issue"):
        raise BusinessError("出库类型不合法")
    cleaned: list[tuple[int, int, Decimal]] = []
    seen: set[int] = set()
    for raw in items:
        product_id = (raw.get("product_id") or "").strip()
        qty = (raw.get("qty") or "").strip()
        price = (raw.get("unit_price") or "").strip()
        if not product_id and not qty and not price:
            continue
        product_id_i = _int(product_id, field="商品", minimum=1)
        qty_i = _int(qty, field="出库数量", minimum=1)
        if product_id_i in seen:
            raise BusinessError("同一张单里同一商品只能出现一次")
        seen.add(product_id_i)
        product = get_product(product_id_i)
        if product is None:
            raise BusinessError("商品 id=%s 不存在" % product_id_i)
        price_d = _money(price, field="成交单价") if price else Decimal(str(product["price"]))
        cleaned.append((product_id_i, qty_i, price_d))
    if not cleaned:
        raise BusinessError("出库单至少要有一行有效明细")

    order_no = _gen_order_no("OUT")
    total = sum(price * qty for _, qty, price in cleaned)
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stock_out_orders (order_no, order_type, customer_name, created_by, status, "
                    "total_amount, remark) VALUES (%s,%s,%s,%s,'draft',%s,%s)",
                    (order_no, order_type, customer_name.strip()[:80], operator_id, total,
                     remark.strip()[:255]),
                )
                order_id = cur.lastrowid
                cur.executemany(
                    "INSERT INTO stock_out_items (order_id, product_id, qty, unit_price, amount) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    [(order_id, pid, qty, price, (price * qty).quantize(Decimal("0.01")))
                     for pid, qty, price in cleaned],
                )
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="出库单")
    return int(order_id)


def confirm_out_order(order_id: int, operator_id: int) -> None:
    """确认出库单：先整体检查库存，再在一个事务里扣减 + 写流水；任何一行不足则整单回滚。"""
    order = get_out_order(order_id)
    if order is None:
        raise BusinessError("出库单不存在")
    if order["status"] == "confirmed":
        raise BusinessError("该出库单已确认，不能重复确认")
    if order["status"] != "draft":
        raise BusinessError("只有草稿状态的单据可以确认（当前：%s）" % order["status"])
    if not order["lines"]:
        raise BusinessError("单据没有明细，不能确认")

    # 预检查：把所有库存不足的商品一次性告诉用户（真正的防线仍是 apply_movement 的条件更新）
    shortages = []
    for item in order["lines"]:
        product = get_product(item["product_id"])
        if product is None:
            raise BusinessError("商品 id=%s 已不存在" % item["product_id"])
        if product["stock"] < item["qty"]:
            shortages.append("%s（现有 %d，需要 %d）" % (product["name"], product["stock"], item["qty"]))
    if shortages:
        raise BusinessError("库存不足，整单未出库：" + "；".join(shortages))

    mv_type = "issue_out" if order["order_type"] == "issue" else "sale_out"
    mv_label = "领料出库" if mv_type == "issue_out" else "销售出库"
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE stock_out_orders SET status='confirmed', confirmed_by=%s, confirmed_at=NOW() "
                    "WHERE id=%s AND status='draft'",
                    (operator_id, order_id),
                )
                if cur.rowcount == 0:
                    raise BusinessError("单据状态已变化，可能已被他人确认")
                for item in order["lines"]:
                    apply_movement(
                        cur,
                        product_id=item["product_id"],
                        movement_type=mv_type,
                        delta=-item["qty"],
                        ref_type="stock_out",
                        ref_id=order_id,
                        operator_id=operator_id,
                        remark="%s %s" % (mv_label, order["order_no"]),
                    )
                cur.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM stock_out_items WHERE order_id = %s", (order_id,)
                )
                items_total = cur.fetchone()[0]
                if abs(Decimal(str(items_total)) - Decimal(str(order["total_amount"]))) > Decimal("0.01"):
                    raise BusinessError("单据金额与明细合计不一致，已阻止确认")
    except BusinessError:
        raise
    except InsufficientStock as exc:
        # 并发下预检查可能失效，这里兜底：整单已回滚
        raise BusinessError("库存不足，整单未出库（并发变化）：%s" % exc)
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="确认出库单")


def cancel_out_order(order_id: int, operator_id: int) -> None:
    order = get_out_order(order_id)
    if order is None:
        raise BusinessError("出库单不存在")
    if order["status"] != "draft":
        raise BusinessError("只有草稿状态的单据可以作废")
    db.execute("UPDATE stock_out_orders SET status='cancelled' WHERE id=%s AND status='draft'", (order_id,))


def delete_out_order(order_id: int) -> None:
    order = get_out_order(order_id)
    if order is None:
        raise BusinessError("出库单不存在")
    if order["status"] != "draft":
        raise BusinessError("只有草稿状态的单据可以删除；已确认的单据请走退货冲销")
    try:
        db.execute("DELETE FROM stock_out_orders WHERE id=%s", (order_id,))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="出库单")


# --------------------------------------------------------------------------- #
# 退货入库（D4）：引用原出库单冲销，累计退货量不得超过已出库量
# --------------------------------------------------------------------------- #
def returnable_items(out_order_id: int) -> list[dict]:
    """某张已确认出库单的可退货明细：已出量 - 已退量（含草稿中的退货单，防止重复占用额度）。"""
    order = get_out_order(out_order_id)
    if order is None:
        raise BusinessError("原出库单不存在")
    if order["status"] != "confirmed":
        raise BusinessError("只有已确认的出库单才能退货")
    rows = db.query_all(
        "SELECT i.product_id, p.sku, p.name, i.qty, i.unit_price, "
        "       COALESCE((SELECT SUM(ri.qty) FROM stock_in_items ri "
        "                 JOIN stock_in_orders ro ON ro.id = ri.order_id "
        "                 WHERE ro.order_type='return_in' AND ro.source_out_order_id = %s "
        "                   AND ro.status IN ('draft','confirmed') AND ri.product_id = i.product_id), 0) AS returned "
        "FROM stock_out_items i JOIN products p ON p.id = i.product_id "
        "WHERE i.order_id = %s ORDER BY i.id",
        (out_order_id, out_order_id),
    )
    items = []
    for r in rows:
        remaining = int(r[3]) - int(r[5])
        items.append(
            {
                "product_id": r[0], "sku": r[1], "name": r[2], "out_qty": int(r[3]),
                "unit_price": float(r[4]), "returned": int(r[5]), "remaining": remaining,
            }
        )
    return items


def create_return_order(*, source_out_order_id: str, items: list[dict], remark: str, operator_id: int) -> int:
    """创建退货入库单（草稿）：单价取原出库单价，数量不得超过可退量。"""
    source_id = _int(source_out_order_id, field="原出库单", minimum=1)
    available = {i["product_id"]: i for i in returnable_items(source_id)}

    cleaned: list[tuple[int, int, Decimal]] = []
    seen: set[int] = set()
    for raw in items:
        product_id = (raw.get("product_id") or "").strip()
        qty = (raw.get("qty") or "").strip()
        if not product_id and not qty:
            continue
        product_id_i = _int(product_id, field="商品", minimum=1)
        qty_i = _int(qty, field="退货数量", minimum=1)
        if product_id_i in seen:
            raise BusinessError("同一张退货单里同一商品只能出现一次")
        seen.add(product_id_i)
        info = available.get(product_id_i)
        if info is None:
            raise BusinessError("商品 id=%s 不在原出库单中" % product_id_i)
        if qty_i > info["remaining"]:
            raise BusinessError(
                "「%s」可退数量只剩 %d（原出库 %d，已退 %d）"
                % (info["name"], info["remaining"], info["out_qty"], info["returned"])
            )
        cleaned.append((product_id_i, qty_i, Decimal(str(info["unit_price"]))))
    if not cleaned:
        raise BusinessError("退货单至少要有一行有效明细")

    order_no = _gen_order_no("RT")
    total = sum(price * qty for _, qty, price in cleaned)
    try:
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stock_in_orders (order_no, order_type, supplier_id, source_out_order_id, "
                    "created_by, status, total_amount, remark) VALUES (%s,'return_in',NULL,%s,%s,'draft',%s,%s)",
                    (order_no, source_id, operator_id, total, remark.strip()[:255]),
                )
                order_id = cur.lastrowid
                cur.executemany(
                    "INSERT INTO stock_in_items (order_id, product_id, qty, unit_price, amount) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    [(order_id, pid, qty, price, (price * qty).quantize(Decimal("0.01")))
                     for pid, qty, price in cleaned],
                )
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc, what="退货入库单")
    return int(order_id)


# --------------------------------------------------------------------------- #
# 库存台账（D5）：期初 + 期间流水 + 期末，累计结存用窗口函数
# --------------------------------------------------------------------------- #
def product_ledger(
    product_id: int,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict:
    """某商品的库存台账。

    **累计结存必须在"全历史"上算，再按查询区间截取**，否则区间内第一条的结存会从 0 开始、
    与 qty_after 对不上（这是台账类页面最常见的错误）。
    做法：子查询里对全部流水做 `SUM(...) OVER (ORDER BY created_at, id)`，外层再按时间过滤。
    """
    product = get_product(product_id)
    if product is None:
        raise BusinessError("商品不存在")
    category = db.query_one(
        "SELECT c.name FROM categories c JOIN products p ON p.category_id = c.id WHERE p.id = %s",
        (product_id,),
    )
    product["category"] = category[0] if category else ""

    from_dt = _parse_day(date_from, end=False)
    to_dt = _parse_day(date_to, end=True)

    conditions = []
    params: list = []
    if from_dt is not None:
        conditions.append("created_at >= %s")
        params.append(from_dt)
    if to_dt is not None:
        conditions.append("created_at < %s")
        params.append(to_dt)
    where = (" AND " + " AND ".join(conditions)) if conditions else ""

    opening = 0
    if from_dt is not None:
        row = db.query_one(
            "SELECT COALESCE(SUM(qty_delta),0) FROM stock_movements "
            "WHERE product_id=%s AND created_at < %s",
            (product_id, from_dt),
        )
        opening = int(row[0])

    base_sql = (
        "FROM (SELECT m.id, m.created_at, m.movement_type, m.qty_delta, m.qty_after, "
        "             m.ref_type, m.ref_id, m.remark, u.username, "
        "             SUM(m.qty_delta) OVER (ORDER BY m.created_at, m.id) AS running_total "
        "      FROM stock_movements m JOIN users u ON u.id = m.operator_id "
        "      WHERE m.product_id = %s) t "
        "WHERE 1 = 1" + where.replace("created_at", "t.created_at")
    )
    filter_params = [product_id, *params]

    total_row = db.query_one("SELECT COUNT(*) " + base_sql, tuple(filter_params))
    total = int(total_row[0])

    page = max(1, int(page))
    page_size = max(1, min(200, int(page_size)))
    offset = (page - 1) * page_size
    rows = db.query_all(
        "SELECT t.id, t.created_at, t.movement_type, t.qty_delta, t.qty_after, "
        "       t.ref_type, t.ref_id, t.remark, t.username, t.running_total "
        + base_sql
        + " ORDER BY t.created_at, t.id LIMIT %s OFFSET %s",
        tuple([*filter_params, page_size, offset]),
    )

    sum_row = db.query_one(
        "SELECT COALESCE(SUM(CASE WHEN qty_delta > 0 THEN qty_delta ELSE 0 END),0), "
        "       COALESCE(SUM(CASE WHEN qty_delta < 0 THEN -qty_delta ELSE 0 END),0), "
        "       COALESCE(SUM(qty_delta),0) "
        + base_sql,
        tuple(filter_params),
    )
    inflow, outflow, net = int(sum_row[0]), int(sum_row[1]), int(sum_row[2])

    return {
        "product": product,
        "opening": opening,
        "inflow": inflow,
        "outflow": outflow,
        "closing": opening + net,
        "rows": [
            {
                "id": r[0], "created_at": r[1], "movement_type": r[2], "qty_delta": r[3],
                "qty_after": r[4], "ref_type": r[5], "ref_id": r[6], "remark": r[7],
                "operator": r[8], "running_total": r[9],
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "date_from": date_from or "",
        "date_to": date_to or "",
    }


def _parse_day(value: str | None, *, end: bool) -> datetime | None:
    """把 YYYY-MM-DD 解析成 datetime；end=True 时取当天 23:59:59 的次日零点（左闭右开）。"""
    text = (value or "").strip()
    if not text:
        return None
    try:
        day = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise BusinessError("日期格式应为 YYYY-MM-DD")
    if end:
        return day + timedelta(days=1)
    return day


# --------------------------------------------------------------------------- #
# 统计与预警（D6）
# --------------------------------------------------------------------------- #
def dashboard_stats(*, with_cost: bool) -> dict:
    """总览指标 + 低库存预警 + 近 30 天出入库趋势 + 出库 Top10 + 分类分布。"""
    today = date.today()
    start_day = today - timedelta(days=29)
    start_dt = datetime.combine(start_day, datetime.min.time())

    totals = db.query_one(
        "SELECT COUNT(*), "
        "       SUM(CASE WHEN status='on_sale' THEN 1 ELSE 0 END), "
        "       COALESCE(SUM(stock),0), "
        "       COALESCE(SUM(price * stock),0), "
        "       SUM(CASE WHEN stock <= safety_stock THEN 1 ELSE 0 END) "
        "FROM products"
    )
    stats = {
        "products": int(totals[0]),
        "on_sale": int(totals[1] or 0),
        "stock_total": int(totals[2]),
        "stock_value": float(totals[3]),
        "low_stock_count": int(totals[4] or 0),
        "with_cost": with_cost,
    }

    if with_cost:
        cost_row = db.query_one(
            "SELECT COALESCE(SUM(p.stock * x.avg_price),0) FROM products p "
            "JOIN (SELECT product_id, AVG(supply_price) AS avg_price FROM product_suppliers "
            "      GROUP BY product_id) x ON x.product_id = p.id"
        )
        stats["stock_cost"] = float(cost_row[0])

    low_rows = db.query_all(
        "SELECT p.id, p.sku, p.name, p.stock, p.safety_stock, (p.safety_stock - p.stock) AS gap, c.name "
        "FROM products p JOIN categories c ON c.id = p.category_id "
        "WHERE p.stock <= p.safety_stock AND p.status = 'on_sale' "
        "ORDER BY gap DESC, p.id LIMIT 12"
    )
    stats["low_stock"] = [
        {"id": r[0], "sku": r[1], "name": r[2], "stock": r[3], "safety_stock": r[4],
         "gap": r[5], "category": r[6]}
        for r in low_rows
    ]

    # 近 30 天趋势：先查有数据的日期，再在 Python 里补齐 30 天（避免模板里画空档）
    trend_rows = db.query_all(
        "SELECT DATE(created_at) AS d, "
        "       SUM(CASE WHEN qty_delta > 0 THEN qty_delta ELSE 0 END), "
        "       SUM(CASE WHEN qty_delta < 0 THEN -qty_delta ELSE 0 END) "
        "FROM stock_movements WHERE created_at >= %s GROUP BY DATE(created_at) ORDER BY d",
        (start_dt,),
    )
    by_day = {str(r[0]): (int(r[1]), int(r[2])) for r in trend_rows}
    trend = []
    for offset in range(30):
        day = start_day + timedelta(days=offset)
        inflow, outflow = by_day.get(str(day), (0, 0))
        trend.append({"day": day.strftime("%m-%d"), "inflow": inflow, "outflow": outflow})
    stats["trend"] = trend
    stats["trend_max"] = max([max(t["inflow"], t["outflow"]) for t in trend] + [1])

    top_rows = db.query_all(
        "SELECT p.id, p.sku, p.name, SUM(-m.qty_delta) AS qty "
        "FROM stock_movements m JOIN products p ON p.id = m.product_id "
        "WHERE m.qty_delta < 0 AND m.created_at >= %s "
        "GROUP BY p.id, p.sku, p.name ORDER BY qty DESC LIMIT 10",
        (start_dt,),
    )
    stats["top_out"] = [
        {"id": r[0], "sku": r[1], "name": r[2], "qty": int(r[3])} for r in top_rows
    ]

    cat_rows = db.query_all(
        "SELECT c.name, COUNT(p.id), COALESCE(SUM(p.stock),0), COALESCE(SUM(p.price * p.stock),0) "
        "FROM categories c LEFT JOIN products p ON p.category_id = c.id "
        "GROUP BY c.id, c.name ORDER BY 4 DESC, 1"
    )
    stats["categories"] = [
        {"name": r[0], "count": int(r[1]), "stock": int(r[2]), "value": float(r[3])} for r in cat_rows
    ]
    return stats

# --------------------------------------------------------------------------- #
# 语义 / 关键词 / 混合检索（E2、E3）
# --------------------------------------------------------------------------- #
SEARCH_MODES = ("semantic", "keyword", "hybrid")


def _search_filters(
    *,
    role_code: str,
    category_id: str | int | None,
    price_min: str | None,
    price_max: str | None,
    in_stock_only: bool,
) -> tuple[list[str], list]:
    """把过滤条件翻成 SQL 片段。过滤在**数据库里**做（向量扫描前下推），不是取回来再筛。"""
    clauses: list[str] = []
    params: list = []
    if role_code in ("viewer",):
        clauses.append("p.status = 'on_sale'")
    if category_id not in (None, "", "0"):
        clauses.append("p.category_id = %s")
        params.append(_int(category_id, field="分类", minimum=1))
    if price_min not in (None, ""):
        clauses.append("p.price >= %s")
        params.append(_money(price_min, field="价格下限"))
    if price_max not in (None, ""):
        clauses.append("p.price <= %s")
        params.append(_money(price_max, field="价格上限"))
    if in_stock_only:
        clauses.append("p.stock > 0")
    return clauses, params


def _where(clauses: list[str]) -> str:
    return ("WHERE " + " AND ".join(clauses)) if clauses else ""


def _search_semantic(
    query: str, clauses: list[str], params: list, limit: int
) -> list[dict]:
    vector = db.vector_literal(encode_query(query))
    rows = db.query_all(
        "SELECT p.id, p.sku, p.name, p.description, c.name, p.price, p.stock, p.safety_stock, p.status, "
        "       l2_distance(p.embedding, %s) AS distance "
        "FROM products p JOIN categories c ON c.id = p.category_id "
        + _where(clauses)
        + " ORDER BY distance APPROXIMATE LIMIT %s",
        tuple([vector, *params, limit]),
    )
    out = []
    for r in rows:
        distance = float(r[9])  # 注意列顺序：0..8 是字段，distance 是第 10 列（索引 9）
        # 向量已归一化：L2 距离 d 与余弦相似度 cos 的关系是 cos = 1 - d²/2
        out.append({
            "id": r[0], "sku": r[1], "name": r[2], "description": r[3], "category": r[4],
            "price": float(r[5]), "stock": r[6], "safety_stock": r[7], "status": r[8], "distance": distance,
            "similarity": round(max(-1.0, min(1.0, 1 - distance * distance / 2)), 4),
            "score": round(distance, 4),
            "match": "semantic",
        })
    return out


def _search_keyword(query: str, clauses: list[str], params: list, limit: int) -> list[dict]:
    rows = db.query_all(
        "SELECT p.id, p.sku, p.name, p.description, c.name, p.price, p.stock, p.safety_stock, p.status, "
        "       MATCH(p.name, p.description) AGAINST(%s) AS score "
        "FROM products p JOIN categories c ON c.id = p.category_id "
        + _where(clauses + ["MATCH(p.name, p.description) AGAINST(%s)"])
        + " ORDER BY score DESC, p.id LIMIT %s",
        tuple([query, *params, query, limit]),
    )
    return [
        {
            "id": r[0], "sku": r[1], "name": r[2], "description": r[3], "category": r[4],
            "price": float(r[5]), "stock": r[6], "safety_stock": r[7], "status": r[8], "distance": None,
            "similarity": None, "score": round(float(r[9]), 4), "match": "keyword",
        }
        for r in rows
    ]


def search_products(
    query: str,
    *,
    role_code: str,
    category_id: str | int | None = None,
    price_min: str | None = None,
    price_max: str | None = None,
    in_stock_only: bool = True,
    mode: str = "semantic",
    top_k: int = 12,
    exact_stock: bool | None = None,
) -> dict:
    """统一检索入口：语义 / 关键词 / 混合（RRF 融合）。

    exact_stock 默认由角色推导（viewer=False，其余 True），调用方忘记传也不会泄露库存；
    显式传值只用于测试或未来的特殊视图。

    混合检索用 Reciprocal Rank Fusion：score = Σ 1/(60 + rank)，
    它只看名次不看原始分数，因此"余弦距离"和"全文相关度"这两种量纲可以直接相加。
    """
    if exact_stock is None:
        exact_stock = role_code not in ("viewer",)
    started = time.perf_counter()
    text = (query or "").strip()
    mode = mode if mode in SEARCH_MODES else "semantic"
    top_k = max(1, min(50, int(top_k or 12)))
    if not text:
        return {
            "query": "", "mode": mode, "results": [], "elapsed_ms": 0.0,
            "semantic_hits": 0, "keyword_hits": 0,
        }

    clauses, params = _search_filters(
        role_code=role_code, category_id=category_id, price_min=price_min,
        price_max=price_max, in_stock_only=in_stock_only,
    )

    semantic_hits = keyword_hits = 0
    if mode == "semantic":
        results = _search_semantic(text, clauses, params, top_k)
        semantic_hits = len(results)
    elif mode == "keyword":
        results = _search_keyword(text, clauses, params, top_k)
        keyword_hits = len(results)
    else:
        pool = max(top_k * 3, 20)
        sem = _search_semantic(text, clauses, params, pool)
        kw = _search_keyword(text, clauses, params, pool)
        semantic_hits, keyword_hits = len(sem), len(kw)
        # 权重 2:1 来自 E5 评测（docs/报告素材/E5-eval）：等权 1:1 时关键词的错答案会把语义的
        # 正确答案挤下去（Top-1 72.5% vs 语义单独 88.2%）；改 2:1 后 76.5%，仍是"混合不占优"的
        # 诚实结论，因此默认模式仍是 semantic，hybrid 作为可选项保留。
        SEMANTIC_WEIGHT, KEYWORD_WEIGHT = 2.0, 1.0
        fused: dict[int, dict] = {}
        for rank, item in enumerate(sem, 1):
            entry = fused.setdefault(item["id"], dict(item, semantic_rank=rank, keyword_rank=None, rrf=0.0))
            entry["rrf"] += SEMANTIC_WEIGHT / (60 + rank)
            entry["match"] = "semantic"
        for rank, item in enumerate(kw, 1):
            entry = fused.get(item["id"])
            if entry is None:
                entry = fused.setdefault(
                    item["id"], dict(item, semantic_rank=None, keyword_rank=rank, rrf=0.0)
                )
                entry["match"] = "keyword"
            else:
                entry["match"] = "both"
            entry["keyword_rank"] = rank
            entry["rrf"] += KEYWORD_WEIGHT / (60 + rank)
            entry["keyword_score"] = item["score"]
        results = sorted(fused.values(), key=lambda x: (-x["rrf"], x["id"]))[:top_k]
        for item in results:
            item["score"] = round(item["rrf"], 4)

    if not exact_stock:
        results = [project_stock(item, exact_stock=False) for item in results]
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    return {
        "query": text, "mode": mode, "results": results, "elapsed_ms": elapsed_ms,
        "semantic_hits": semantic_hits, "keyword_hits": keyword_hits,
    }

# --------------------------------------------------------------------------- #
# E6 权限感知：字段投影与商品详情
# --------------------------------------------------------------------------- #
def stock_level(stock: int, safety_stock: int) -> str:
    """把精确库存折算成对外可公开的状态词（viewer 看这个，不看数字）。"""
    if stock <= 0:
        return "无货"
    if stock <= safety_stock:
        return "紧张"
    return "有货"


def project_stock(item: dict, *, exact_stock: bool) -> dict:
    """按角色投影库存字段：精确数量属于内部经营数据，对外只给状态。

    注意是"不返回"而不是"返回了前端再隐藏"——后者在接口层等于没隔离。
    """
    if exact_stock:
        return item
    level = stock_level(int(item.get("stock", 0)), int(item.get("safety_stock", 0)))
    item = {k: v for k, v in item.items() if k not in ("stock", "safety_stock")}
    item["stock_level"] = level
    return item


def product_detail(product_id: int, *, role_code: str) -> dict | None:
    """商品详情：viewer 只看公开字段；operator 加精确库存；admin 再加供货与成本。"""
    product = get_product(product_id)
    if product is None:
        return None
    if role_code == "viewer" and product["status"] != "on_sale":
        return None  # 下架商品对 viewer 等同于不存在
    category = db.query_one(
        "SELECT c.name FROM categories c JOIN products p ON p.category_id = c.id WHERE p.id = %s",
        (product_id,),
    )
    detail = {
        "id": product["id"], "sku": product["sku"], "name": product["name"],
        "description": product["description"], "category": category[0] if category else "",
        "price": product["price"], "status": product["status"],
        "stock": product["stock"], "safety_stock": product["safety_stock"],
        "image_url": product["image_url"],
    }
    if role_code in ("admin", "operator"):
        rows = db.query_all(
            "SELECT s.name, s.contact_name, s.phone, ps.supply_price, ps.min_order_qty, ps.lead_time_days "
            "FROM product_suppliers ps JOIN suppliers s ON s.id = ps.supplier_id "
            "WHERE ps.product_id = %s ORDER BY ps.supply_price",
            (product_id,),
        )
        detail["suppliers"] = [
            {
                "name": r[0], "contact_name": r[1], "phone": r[2],
                "supply_price": float(r[3]) if role_code == "admin" else None,
                "min_order_qty": r[4], "lead_time_days": r[5],
            }
            for r in rows
        ]
    return detail

# --------------------------------------------------------------------------- #
# E4：相似商品推荐（item-item）
# --------------------------------------------------------------------------- #
def similar_products(product_id: int, *, role_code: str, top_k: int = 5) -> dict:
    """以该商品的向量做近邻，返回相似商品。

    为什么先把向量读出来再当参数传：
      `ORDER BY l2_distance(embedding, (SELECT ...)) APPROXIMATE` 会被引擎拒绝
      （B3 阶段实测报 "without column ref or vector const expr"），
      近似检索要求查询向量是**字面量或列引用**。

    行级隔离（与 `product_detail` 口径一致）：下架商品对 viewer 等同于不存在。
    只过滤结果集是不够的——返回里的 `source` 就带着商品名，viewer 拿一个下架商品 id
    来查相似推荐，就能绕过详情页的 404 读到它的名称。因此这里先校验源商品可见性，
    并且**用与"商品不存在"完全相同的提示**，不额外暴露"该 id 存在但已下架"。
    """
    product = db.query_one(
        "SELECT id, name, embedding, status FROM products WHERE id = %s", (product_id,)
    )
    if product is None:
        raise BusinessError("商品不存在")
    if role_code == "viewer" and product[3] != "on_sale":
        raise BusinessError("商品不存在")
    raw = product[2]
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    vector = raw if isinstance(raw, str) else db.vector_literal(list(raw))

    clauses = ["p.id <> %s"]
    params: list = [product_id]
    if role_code == "viewer":
        clauses.append("p.status = 'on_sale'")
    top_k = max(1, min(20, int(top_k or 5)))
    rows = db.query_all(
        "SELECT p.id, p.sku, p.name, c.name, p.price, p.stock, p.safety_stock, p.status, "
        "       l2_distance(p.embedding, %s) AS distance "
        "FROM products p JOIN categories c ON c.id = p.category_id "
        "WHERE " + " AND ".join(clauses) +
        " ORDER BY distance APPROXIMATE LIMIT %s",
        tuple([vector, *params, top_k]),
    )
    items = []
    for r in rows:
        distance = float(r[8])
        items.append({
            "id": r[0], "sku": r[1], "name": r[2], "category": r[3],
            "price": float(r[4]), "stock": r[5], "safety_stock": r[6], "status": r[7],
            "distance": distance,
            "similarity": round(max(-1.0, min(1.0, 1 - distance * distance / 2)), 4),
        })
    if role_code == "viewer":
        items = [project_stock(item, exact_stock=False) for item in items]
    return {"source": {"id": product[0], "name": product[1]}, "results": items}