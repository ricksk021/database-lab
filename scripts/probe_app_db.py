"""应用运行时可行性验证（在 WSL ext4 上运行）。

验证「FastAPI 进程内嵌入 seekdb + PyMySQL 执行 SQL + BGE 生成向量 + ANN 检索 + 全文索引」这条链路：
1. pylibseekdb.open() 启动嵌入式引擎（数据目录必须在 ext4）
2. 用 connection_options() 交给 PyMySQL，走 MySQL 协议执行普通 SQL
3. 建表含 VECTOR(512) 列 + HNSW(l2) 向量索引 + ik 全文索引
4. 写入 BGE 向量后做 ANN Top-K，并与业务字段 JOIN
5. 确认 refresh_index 后新数据立即可检索
"""

import time
from pathlib import Path

import numpy as np
import pymysql
import pylibseekdb as seekdb
from sentence_transformers import SentenceTransformer

DATA_DIR = Path.home() / "seekdb-labs" / "app-data" / "probe.db"
MODEL_PATH = Path.home() / "seekdb-labs" / "models" / "bge-small-zh-v1.5"
DB_NAME = "probe_shop"
QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："


def main() -> int:
    if DATA_DIR.exists():
        import shutil

        shutil.rmtree(DATA_DIR)
    DATA_DIR.parent.mkdir(parents=True, exist_ok=True)

    print("== 1. open embedded seekdb ==")
    t0 = time.perf_counter()
    inst = seekdb.open(db_dir=str(DATA_DIR))
    print("   opened in %.2fs: %s" % (time.perf_counter() - t0, inst.db_dir))
    opts = inst.connection_options()
    print("   connection_options:", {k: v for k, v in opts.items() if k != "password"})

    print("== 2. create database via pymysql ==")
    boot = pymysql.connect(**opts, autocommit=True, charset="utf8mb4")
    with boot.cursor() as cur:
        cur.execute("CREATE DATABASE IF NOT EXISTS %s" % DB_NAME)
        cur.execute("SHOW DATABASES")
        print("   databases:", [r[0] for r in cur.fetchall()])
    boot.close()

    print("== 3. create tables (categories / products) ==")
    conn = pymysql.connect(**opts, database=DB_NAME, autocommit=False, charset="utf8mb4")
    with conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS products")
        cur.execute("DROP TABLE IF EXISTS categories")
        cur.execute(
            """
            CREATE TABLE categories (
                id INT PRIMARY KEY,
                name VARCHAR(40) NOT NULL UNIQUE
            ) ORGANIZATION = HEAP
            """
        )
        cur.execute(
            """
            CREATE TABLE products (
                id INT PRIMARY KEY AUTO_INCREMENT,
                name VARCHAR(120) NOT NULL,
                description TEXT NOT NULL,
                category_id INT NOT NULL,
                price DECIMAL(10,2) NOT NULL,
                stock INT NOT NULL DEFAULT 0,
                embedding VECTOR(512) NOT NULL,
                VECTOR INDEX idx_vec (embedding) WITH (DISTANCE=l2, TYPE=hnsw, LIB=vsag, SYNC_MODE=ASYNC),
                FULLTEXT INDEX idx_ft (name, description) WITH PARSER ik,
                KEY idx_cat (category_id),
                CONSTRAINT fk_products_category FOREIGN KEY (category_id) REFERENCES categories (id),
                CONSTRAINT ck_stock CHECK (stock >= 0)
            ) ORGANIZATION = HEAP
            """
        )
        cur.executemany("INSERT INTO categories (id, name) VALUES (%s,%s)", [(1, "照明"), (2, "外设")])
        conn.commit()
    print("   tables created")

    print("== 4. encode + insert ==")
    model = SentenceTransformer(str(MODEL_PATH), device="cpu", local_files_only=True)
    items = [
        ("宿舍便携LED小台灯", "USB供电，三档调光，可夹在书桌或床头，适合学生宿舍使用", 1, 39.90, 25),
        ("护眼大屏台灯", "国AA级照度，无频闪，适合长时间阅读与书写，桌面放置", 1, 159.00, 8),
        ("静音机械键盘", "87键布局，红轴静音，适合宿舍夜间使用", 2, 299.00, 12),
    ]
    texts = [name + "。" + desc for name, desc, *_ in items]
    emb = model.encode(texts, normalize_embeddings=True, convert_to_numpy=True).astype(np.float32)
    print("   embedding shape:", emb.shape, "norms:", np.linalg.norm(emb, axis=1).round(6))
    def vec_literal(arr) -> str:
        # seekdb 的 VECTOR 列以字符串字面量接收，如 '[0.1,0.2,...]'
        return "[" + ",".join("%.8f" % float(x) for x in arr) + "]"

    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO products (name, description, category_id, price, stock, embedding) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            [(n, d, c, p, s, vec_literal(e)) for (n, d, c, p, s), e in zip(items, emb)],
        )
        conn.commit()
    print("   inserted rows:", len(items))

    print("== 5. refresh index ==")
    t0 = time.perf_counter()
    with conn.cursor() as cur:
        cur.execute("CALL dbms_index_manager.REFRESH()")
    print("   refreshed in %.2fs" % (time.perf_counter() - t0))

    print("== 6. semantic Top-K with JOIN + filter ==")
    q = "适合宿舍用的便携小台灯"
    qv = (
        model.encode([QUERY_INSTRUCTION + q], normalize_embeddings=True, convert_to_numpy=True)
        .astype(np.float32)[0]
    )
    sql = """
        SELECT p.id, p.name, p.price, p.stock, c.name AS category,
               l2_distance(p.embedding, %s) AS distance
        FROM products p
        JOIN categories c ON c.id = p.category_id
        WHERE p.stock > 0
        ORDER BY distance APPROXIMATE
        LIMIT 3
    """
    t0 = time.perf_counter()
    with conn.cursor() as cur:
        cur.execute(sql, (vec_literal(qv),))
        rows = cur.fetchall()
    print("   query took %.4fs" % (time.perf_counter() - t0))
    for r in rows:
        print("   ", r)

    print("== 7. fulltext search (ik) ==")
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, name FROM products "
            "WHERE MATCH(name, description) AGAINST('台灯' IN NATURAL LANGUAGE MODE)"
        )
        print("   fulltext hits:", cur.fetchall())

    print("== 8. transaction rollback on CHECK violation ==")
    with conn.cursor() as cur:
        cur.execute("UPDATE products SET stock = stock - 100 WHERE id = 1")
        try:
            conn.commit()
            print("   !! expected CHECK violation, none raised")
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            print("   rollback ok:", type(exc).__name__)

    conn.close()
    inst.close()
    print("PROBE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
