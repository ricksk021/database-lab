"""初始化应用数据库（B1 + B2）。

执行内容：
  1. 建库 + 应用 sql/01_schema.sql（11 张表）
  2. 应用 sql/02_seed.sql（角色、分类、供应商）
  3. 生成用户（6 个，scrypt 口令散列）
  4. 生成商品（200 条）+ BGE 512 维向量 + 初始库存流水（adjust）
  5. 生成供货关系（每个商品 1 个主供应商，另有 30 个次供应商）
  6. 生成单据：采购入库 30（27 确认 + 3 草稿）、销售出库 30（27 确认 + 3 草稿）、退货入库 5
  7. 刷新向量索引
  8. 自检：行数、库存恒等式 Σqty_delta = products.stock、无非负库存、语义检索抽检

用法（WSL，ext4 上）：
    ~/seekdb-labs/app/.venv/bin/python /mnt/f/db-lab/scripts/init_app_db.py --reset
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pymysql

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from app import db  # noqa: E402
from app.config import settings  # noqa: E402
from app.embedding import encode_passages, encode_query, get_model  # noqa: E402
from app.inventory import InsufficientStock, apply_movement  # noqa: E402
from app.security import hash_password  # noqa: E402
from seed.products_seed import PRODUCTS, describe  # noqa: E402

RNG = random.Random(20261126)
DEFAULT_PASSWORD = "Lab@2026"
# 商品与期初流水统一用这个早期时间：必须早于所有业务单据的时间，
# 否则按 created_at 排序的"累计结存"会与 qty_after 不一致（B3 阶段踩过这个坑）。
OPENING_TIME = datetime(2026, 9, 1, 9, 0, 0)
OPENING_MOVEMENT_TIME = datetime(2026, 9, 1, 9, 5, 0)

USERS = [
    # (id, username, 姓名, 角色 id)
    (1, "admin1", "张管理", 1),
    (2, "admin2", "李管理", 1),
    (3, "op1", "王仓管", 2),
    (4, "op2", "赵仓管", 2),
    (5, "view1", "陈前台", 3),
    (6, "view2", "刘前台", 3),
]

# 类目 → 主供应商 id（与 sql/02_seed.sql 的供应商顺序对应）
CATEGORY_SUPPLIER = {
    "照明": 1,
    "外设": 2,
    "收纳": 3,
    "小家电": 4,
    "厨房用具": 5,
    "清洁用品": 6,
    "文具": 7,
    "数码配件": 8,
    "户外": 9,
    "床品": 10,
    "卫浴": 11,
    "宠物": 12,
}


# --------------------------------------------------------------------------- #
# SQL 工具
# --------------------------------------------------------------------------- #
def split_statements(sql_text: str) -> list[str]:
    lines = [ln for ln in sql_text.splitlines() if not ln.strip().startswith("--")]
    body = "\n".join(lines)
    return [s.strip() for s in body.split(";") if s.strip()]


def apply_sql_file(cur, path: Path, *, tolerate_duplicates: bool = False) -> int:
    statements = split_statements(path.read_text(encoding="utf-8"))
    applied = 0
    for stmt in statements:
        try:
            cur.execute(stmt)
            applied += 1
        except pymysql.err.IntegrityError as exc:
            if tolerate_duplicates and exc.args and exc.args[0] == 1062:
                continue  # 已存在（重复执行）
            raise
    return applied


# --------------------------------------------------------------------------- #
# 各段种子
# --------------------------------------------------------------------------- #
def ensure_database() -> None:
    with db.connect(database=None, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE DATABASE IF NOT EXISTS %s" % settings.db_name)
    print("① 数据库就绪：%s" % settings.db_name)


def apply_schema_and_base_seed() -> None:
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            n = apply_sql_file(cur, settings.schema_path)
            print("② 建表完成：%d 条 DDL" % n)
            n2 = apply_sql_file(cur, REPO / "sql" / "02_seed.sql", tolerate_duplicates=True)
            print("   静态种子：%d 条语句（角色/分类/供应商）" % n2)


def seed_users() -> dict[str, int]:
    created = 0
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM users")
            if cur.fetchone()[0] > 0:
                print("③ 用户已存在，跳过")
                return {}
            for uid, username, full_name, role_id in USERS:
                pwd_hash, salt = hash_password(DEFAULT_PASSWORD)
                cur.execute(
                    "INSERT INTO users (id, username, password_hash, salt, role_id, full_name, email) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (uid, username, pwd_hash, salt, role_id, full_name, "%s@dblab.local" % username),
                )
                created += 1
    print("③ 用户：%d 个（初始口令 %s）" % (created, DEFAULT_PASSWORD))
    return {u[1]: u[0] for u in USERS}


def seed_products() -> list[dict]:
    """写入 200 条商品 + 向量 + 初始库存流水。"""
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM products")
            if cur.fetchone()[0] > 0:
                print("④ 商品已存在，跳过")
                return []

    texts = [describe(name, attrs, scenes) for _, name, _, _, _, _, attrs, scenes in PRODUCTS]
    emb = encode_passages(texts)
    assert emb.shape == (len(PRODUCTS), settings.embedding_dim), emb.shape

    rows = []
    for i, (sku, name, cat, price, stock, safety, attrs, scenes) in enumerate(PRODUCTS, start=1):
        rows.append(
            {
                "id": i,
                "sku": sku,
                "name": name,
                "category": cat,
                "price": price,
                "stock": stock,
                "safety_stock": safety,
                "status": "on_sale" if i % 20 != 0 else "off_sale",  # 每 20 个留 1 个下架
                "description": texts[i - 1],
                "vector": db.vector_literal(emb[i - 1]),
            }
        )

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, name FROM categories")
            cat_ids = {name: cid for cid, name in cur.fetchall()}
            missing = {r["category"] for r in rows} - set(cat_ids)
            if missing:
                raise RuntimeError("商品引用了不存在的分类：%s" % missing)

            cur.executemany(
                "INSERT INTO products (id, sku, name, description, category_id, price, stock, "
                "safety_stock, status, embedding, created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                [
                    (
                        r["id"], r["sku"], r["name"], r["description"], cat_ids[r["category"]],
                        r["price"], r["stock"], r["safety_stock"], r["status"], r["vector"],
                        OPENING_TIME,
                    )
                    for r in rows
                ],
            )
            # 初始库存写一条 adjust 流水，保证 Σdelta = stock 恒等式成立；
            # 时间必须早于所有业务流水（见 OPENING_MOVEMENT_TIME 注释）
            for r in rows:
                if r["stock"] > 0:
                    cur.execute(
                        "INSERT INTO stock_movements (product_id, movement_type, qty_delta, qty_after, "
                        "ref_type, ref_id, operator_id, remark, created_at) "
                        "VALUES (%s,'adjust',%s,%s,'manual',NULL,1,%s,%s)",
                        (r["id"], r["stock"], r["stock"], "期初库存", OPENING_MOVEMENT_TIME),
                    )
    print(
        "④ 商品：%d 条（含 512 维向量），初始库存流水 %d 条"
        % (len(rows), sum(1 for r in rows if r["stock"] > 0))
    )
    return rows


def seed_product_suppliers(rows: list[dict]) -> int:
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM product_suppliers")
            if cur.fetchone()[0] > 0:
                print("⑤ 供货关系已存在，跳过")
                return 0

    links = []
    for r in rows:
        primary = CATEGORY_SUPPLIER[r["category"]]
        links.append((r["id"], primary, round(r["price"] * 0.62, 2), 10, 7, 1))
    # 30 个商品再挂一个次供应商（供货价略高、周期略长）
    for r in RNG.sample(rows, 30):
        primary = CATEGORY_SUPPLIER[r["category"]]
        second = primary % 12 + 1
        if second == primary:
            second = second % 12 + 1
        links.append((r["id"], second, round(r["price"] * 0.71, 2), 20, 12, 0))

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO product_suppliers (product_id, supplier_id, supply_price, "
                "min_order_qty, lead_time_days, is_primary) VALUES (%s,%s,%s,%s,%s,%s)",
                links,
            )
    print("⑤ 供货关系：%d 条（每个商品 1 个主供应商 + 30 个次供应商）" % len(links))
    return len(links)


def seed_orders(rows: list[dict]) -> dict:
    """生成入库/出库/退货单据，库存变动全部走 apply_movement。"""
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM stock_in_orders")
            if cur.fetchone()[0] > 0:
                print("⑥ 单据已存在，跳过")
                return {}

    sellable = [r for r in rows if r["status"] == "on_sale" and r["stock"] > 0]
    now = datetime(2026, 11, 26, 20, 0, 0)
    stats = {"in": 0, "in_draft": 0, "out": 0, "out_draft": 0, "return": 0, "skipped_items": 0}
    out_orders: list[tuple[int, list[tuple[int, int, float]]]] = []

    # 先把 60 张采购/销售单的"时间 + 内容"规划好，再**按时间升序**写入。
    # 原因：stock_movements.qty_after 是按写入顺序累加出来的，
    # 若写入顺序与 created_at 顺序不一致，按时间排序的"累计结存"就会和 qty_after 对不上。
    specs = []
    for i in range(1, 31):
        specs.append(
            {
                "kind": "in",
                "no": i,
                "ts": now - timedelta(days=RNG.randint(3, 55), hours=RNG.randint(0, 20)),
                "draft": i > 27,
                "operator": RNG.choice([1, 2, 3, 4]),
                "supplier_id": RNG.randint(1, 12),
                "picks": RNG.sample(rows, RNG.randint(1, 4)),
            }
        )
    for i in range(1, 31):
        specs.append(
            {
                "kind": "out",
                "no": i,
                "ts": now - timedelta(days=RNG.randint(3, 40), hours=RNG.randint(0, 20)),
                "draft": i > 27,
                "operator": RNG.choice([1, 2, 3, 4]),
                "picks": RNG.sample(sellable, RNG.randint(1, 3)),
            }
        )
    specs.sort(key=lambda s: (s["ts"], s["kind"], s["no"]))

    for spec in specs:
        created = spec["ts"]
        is_draft = spec["draft"]
        operator = spec["operator"]
        if spec["kind"] == "in":
            order_no = "IN%s%03d" % (created.strftime("%Y%m%d"), spec["no"])
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO stock_in_orders (order_no, order_type, supplier_id, created_by, "
                        "confirmed_by, status, total_amount, remark, created_at, confirmed_at) "
                        "VALUES (%s,'purchase',%s,%s,%s,%s,0,%s,%s,%s)",
                        (
                            order_no, spec["supplier_id"], operator,
                            None if is_draft else 1,
                            "draft" if is_draft else "confirmed",
                            "待确认采购单" if is_draft else "采购入库",
                            created,
                            None if is_draft else created + timedelta(hours=2),
                        ),
                    )
                    order_id = cur.lastrowid
                    total = 0.0
                    for r in spec["picks"]:
                        qty = RNG.randint(5, 40)
                        unit_price = round(r["price"] * RNG.uniform(0.55, 0.68), 2)
                        amount = round(qty * unit_price, 2)
                        cur.execute(
                            "INSERT INTO stock_in_items (order_id, product_id, qty, unit_price, amount) "
                            "VALUES (%s,%s,%s,%s,%s)",
                            (order_id, r["id"], qty, unit_price, amount),
                        )
                        total = round(total + amount, 2)
                        if not is_draft:
                            apply_movement(
                                cur, product_id=r["id"], movement_type="purchase_in", delta=qty,
                                ref_type="stock_in", ref_id=order_id, operator_id=operator,
                                remark="采购入库 %s" % order_no,
                                created_at=created + timedelta(hours=2),
                            )
                    cur.execute("UPDATE stock_in_orders SET total_amount=%s WHERE id=%s", (total, order_id))
            if is_draft:
                stats["in_draft"] += 1
            else:
                stats["in"] += 1
        else:
            order_no = "OUT%s%03d" % (created.strftime("%Y%m%d"), spec["no"])
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO stock_out_orders (order_no, order_type, customer_name, created_by, "
                        "confirmed_by, status, total_amount, remark, created_at, confirmed_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,0,%s,%s,%s)",
                        (
                            order_no,
                            "sale" if spec["no"] % 4 else "issue",
                            "散客" if spec["no"] % 4 else "行政部",
                            operator,
                            None if is_draft else 3,
                            "draft" if is_draft else "confirmed",
                            "待确认销售单" if is_draft else "门店销售",
                            created,
                            None if is_draft else created + timedelta(hours=1),
                        ),
                    )
                    order_id = cur.lastrowid
                    total = 0.0
                    items = []
                    for r in spec["picks"]:
                        qty = RNG.randint(1, 4)
                        amount = round(qty * r["price"], 2)
                        if not is_draft:
                            try:
                                apply_movement(
                                    cur, product_id=r["id"], movement_type="sale_out", delta=-qty,
                                    ref_type="stock_out", ref_id=order_id, operator_id=operator,
                                    remark="销售出库 %s" % order_no,
                                    created_at=created + timedelta(hours=1),
                                )
                            except InsufficientStock:
                                stats["skipped_items"] += 1
                                continue
                        cur.execute(
                            "INSERT INTO stock_out_items (order_id, product_id, qty, unit_price, amount) "
                            "VALUES (%s,%s,%s,%s,%s)",
                            (order_id, r["id"], qty, r["price"], amount),
                        )
                        items.append((r["id"], qty, float(r["price"])))
                        total = round(total + amount, 2)
                    if not items:
                        cur.execute("DELETE FROM stock_out_orders WHERE id=%s", (order_id,))
                        continue
                    cur.execute("UPDATE stock_out_orders SET total_amount=%s WHERE id=%s", (total, order_id))
                    out_orders.append((order_id, items))
            if is_draft:
                stats["out_draft"] += 1
            else:
                stats["out"] += 1

    # ---------- 退货入库 5 单（引用已确认出库单） ----------
    # 退货时间统一放在"所有采购/销售流水之后"（now-2d ~ now-1d），
    # 保证时间序与写入序一致（退货是最后写入的一批流水）。
    for k, (src_id, items) in enumerate(RNG.sample(out_orders, 5), start=1):
        created = now - timedelta(days=RNG.randint(1, 2), hours=RNG.randint(0, 12))
        operator = RNG.choice([1, 2, 3])
        order_no = "RT%s%03d" % (created.strftime("%Y%m%d"), k)
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stock_in_orders (order_no, order_type, supplier_id, source_out_order_id, "
                    "created_by, confirmed_by, status, total_amount, remark, created_at, confirmed_at) "
                    "VALUES (%s,'return_in',NULL,%s,%s,1,'confirmed',0,%s,%s,%s)",
                    (order_no, src_id, operator, "客户退货，原单 #%s" % src_id, created,
                     created + timedelta(hours=1)),
                )
                order_id = cur.lastrowid
                prod_id, qty, price = items[0]
                back = max(1, qty // 2)
                amount = round(back * price, 2)
                cur.execute(
                    "INSERT INTO stock_in_items (order_id, product_id, qty, unit_price, amount) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    (order_id, prod_id, back, price, amount),
                )
                apply_movement(
                    cur, product_id=prod_id, movement_type="return_in", delta=back,
                    ref_type="stock_in", ref_id=order_id, operator_id=operator,
                    remark="退货入库 %s" % order_no, created_at=created + timedelta(hours=1),
                )
                cur.execute("UPDATE stock_in_orders SET total_amount=%s WHERE id=%s", (amount, order_id))
        stats["return"] += 1

    print(
        "⑥ 单据：入库 %d(+%d 草稿)、出库 %d(+%d 草稿)、退货 %d；因库存不足跳过的出库行 %d"
        % (stats["in"], stats["in_draft"], stats["out"], stats["out_draft"], stats["return"],
           stats["skipped_items"])
    )
    return stats


def refresh_index() -> None:
    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("CALL dbms_index_manager.REFRESH()")
    print("⑦ 向量索引已刷新")


def verify() -> dict:
    """硬性自检：行数、库存恒等式、非负库存、单据金额一致性、语义检索抽检。"""
    result: dict = {"ok": True, "checks": []}

    def add(name: str, ok: bool, detail=""):
        result["checks"].append({"name": name, "ok": ok, "detail": detail})
        print("   [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))
        if not ok:
            result["ok"] = False

    with db.connect(settings.db_name, autocommit=True) as conn:
        with conn.cursor() as cur:
            counts = {}
            for t in (
                "roles", "users", "categories", "suppliers", "products", "product_suppliers",
                "stock_in_orders", "stock_in_items", "stock_out_orders", "stock_out_items",
                "stock_movements",
            ):
                cur.execute("SELECT COUNT(*) FROM %s" % t)
                counts[t] = cur.fetchone()[0]
            result["counts"] = counts
            add("商品 200 条", counts["products"] == 200, str(counts["products"]))
            add("分类 12 个", counts["categories"] == 12, str(counts["categories"]))
            add("供应商 12 家", counts["suppliers"] == 12, str(counts["suppliers"]))
            add("用户 6 个", counts["users"] == 6, str(counts["users"]))
            add("供货关系 > 200 条", counts["product_suppliers"] > 200, str(counts["product_suppliers"]))
            add("入库单 35 张（30 采购 + 5 退货）", counts["stock_in_orders"] == 35,
                str(counts["stock_in_orders"]))
            add("出库单 30 张", counts["stock_out_orders"] == 30, str(counts["stock_out_orders"]))

            cur.execute(
                "SELECT COUNT(*) FROM (SELECT p.id, p.stock, COALESCE(SUM(m.qty_delta),0) AS s "
                "FROM products p LEFT JOIN stock_movements m ON m.product_id = p.id "
                "GROUP BY p.id, p.stock HAVING p.stock <> COALESCE(SUM(m.qty_delta),0)) t"
            )
            bad = cur.fetchone()[0]
            add("库存恒等式 Σqty_delta = stock（全表）", bad == 0, "不一致商品数 %d" % bad)

            # 更强的不变量：按时间排序的累计结存必须等于每条流水记录的 qty_after
            cur.execute(
                "SELECT COUNT(*) FROM ("
                "  SELECT id, qty_after, "
                "         SUM(qty_delta) OVER (PARTITION BY product_id ORDER BY created_at, id) AS running "
                "  FROM stock_movements"
                ") t WHERE t.running <> t.qty_after"
            )
            bad_running = cur.fetchone()[0]
            add("台账累计结存 = qty_after（按时间排序）", bad_running == 0, "不一致行数 %d" % bad_running)

            cur.execute("SELECT COUNT(*) FROM products WHERE stock < 0")
            neg = cur.fetchone()[0]
            add("无负库存", neg == 0, str(neg))

            cur.execute(
                "SELECT COUNT(*) FROM (SELECT o.id FROM stock_in_orders o "
                "JOIN stock_in_items i ON i.order_id=o.id GROUP BY o.id, o.total_amount "
                "HAVING ABS(o.total_amount - SUM(i.amount)) > 0.01) t"
            )
            add("入库单金额 = 明细合计", cur.fetchone()[0] == 0)

            cur.execute(
                "SELECT COUNT(*) FROM (SELECT o.id FROM stock_out_orders o "
                "JOIN stock_out_items i ON i.order_id=o.id GROUP BY o.id, o.total_amount "
                "HAVING ABS(o.total_amount - SUM(i.amount)) > 0.01) t"
            )
            add("出库单金额 = 明细合计", cur.fetchone()[0] == 0)

            cur.execute("SELECT COUNT(*) FROM products WHERE stock <= safety_stock AND status='on_sale'")
            result["low_stock"] = cur.fetchone()[0]
            add("存在低库存商品（供预警演示）", result["low_stock"] > 0,
                "低库存 %d 个" % result["low_stock"])

            # ENUM 过滤回归：ENUM 列不进索引，等值过滤必须可用（见 sql/01_schema.sql 文件头）
            cur.execute("SELECT COUNT(*) FROM stock_movements WHERE movement_type='purchase_in'")
            n_purchase = cur.fetchone()[0]
            add("ENUM 等值过滤可用（movement_type）", n_purchase > 0, "purchase_in 流水 %d 条" % n_purchase)
            cur.execute("SELECT COUNT(*) FROM stock_out_orders WHERE status='confirmed'")
            n_out = cur.fetchone()[0]
            add("ENUM 等值过滤可用（订单 status）", n_out > 0, "confirmed 出库单 %d 张" % n_out)
            cur.execute(
                "SELECT COUNT(*) FROM stock_movements WHERE ref_type='stock_in' AND ref_id IS NOT NULL"
            )
            add("按单据反查流水可用（ref_type + ref_id）", cur.fetchone()[0] > 0)

            probes = [
                ("适合宿舍用的便携小台灯", {"照明"}),
                ("宿舍晚上敲键盘不想吵到室友", {"外设"}),
                ("厨房空间小想省地方的收纳", {"收纳", "厨房用具"}),
                ("给猫玩的玩具", {"宠物"}),
                ("夏天宿舍太热想降温", {"小家电"}),
            ]
            semantic = []
            for q, expect_cats in probes:
                vec = db.vector_literal(encode_query(q))
                cur.execute(
                    "SELECT p.name, c.name, l2_distance(p.embedding, %s) AS d FROM products p "
                    "JOIN categories c ON c.id=p.category_id "
                    "WHERE p.status='on_sale' AND p.stock>0 ORDER BY d APPROXIMATE LIMIT 1",
                    (vec,),
                )
                row = cur.fetchone()
                semantic.append(
                    {
                        "query": q,
                        "top1": row[0] if row else None,
                        "category": row[1] if row else None,
                        "expect_any_of": sorted(expect_cats),
                        "distance": float(row[2]) if row else None,
                    }
                )
                add(
                    "检索抽检：%s" % q,
                    bool(row) and row[1] in expect_cats,
                    ("%s / %s" % (row[0], row[1])) if row else "无结果",
                )
            result["semantic_probes"] = semantic

    getter = getattr(get_model(), "get_embedding_dimension", None) or getattr(
        get_model(), "get_sentence_embedding_dimension"
    )
    result["model_dim"] = int(getter())
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="删除数据目录后重建（会清空所有数据）")
    args = parser.parse_args()

    if args.reset and settings.data_dir.exists():
        shutil.rmtree(settings.data_dir)
        print("已删除数据目录：%s" % settings.data_dir)

    db.start(settings.data_dir, settings.db_name)
    print("seekdb 启动：%s" % settings.data_dir)
    ensure_database()
    apply_schema_and_base_seed()
    seed_users()
    rows = seed_products()
    if rows:
        seed_product_suppliers(rows)
        seed_orders(rows)
    refresh_index()

    print("\n==== 自检 ====")
    summary = verify()
    if summary["ok"]:
        print("\n初始化完成，全部自检通过。")

    out_dir = REPO / "docs" / "报告素材" / "B2-seed"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "seed-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("自检结果写入：%s" % (out_dir / "seed-summary.json"))

    db.stop()
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
