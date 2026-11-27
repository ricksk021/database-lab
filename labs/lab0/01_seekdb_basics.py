from pathlib import Path
import shutil

import pyseekdb
from pyseekdb import HNSWConfiguration


# ============================================================
# 实验0：SeekDB 基础操作
#
# 本实验使用人工构造的 3 维向量。
# 不使用任何 Embedding 模型。
# 不需要下载模型。
# 不需要大语言模型 API。
# ============================================================


# ============================================================
# 1. 准备数据库目录
# ============================================================

DB_PATH = Path("./seekdb_lab0.db")

# 为了保证每次运行实验都从完全相同的状态开始，
# 如果上一次运行留下了数据库目录，就先删除。
if DB_PATH.exists():
    if DB_PATH.is_dir():
        shutil.rmtree(DB_PATH)
    else:
        DB_PATH.unlink()

print("① 准备数据库目录完成")


# ============================================================
# 2. 创建数据库 lab0
# ============================================================

# AdminClient 用于数据库级别的管理操作。
# 注意：database="lab0" 本身不会自动创建数据库，
# 因此这里首先显式创建 lab0。
admin = pyseekdb.AdminClient(
    path=str(DB_PATH)
)

admin.create_database(
    "lab0"
)

print("② 数据库 lab0 创建成功")


# ============================================================
# 3. 创建 SeekDB Client
# ============================================================

# 数据库已经存在，现在创建 Client 连接 lab0。
client = pyseekdb.Client(
    path=str(DB_PATH),
    database="lab0"
)

print("③ SeekDB Client 创建成功")


# ============================================================
# 4. 创建 Collection
# ============================================================

# dimension=3：每个向量包含 3 个数字。
# distance="l2"：使用欧氏距离。
# embedding_function=None：不自动调用 Embedding 模型，
# 所有向量均由我们自己提供。
vector_config = HNSWConfiguration(
    dimension=3,
    distance="l2"
)

collection = client.create_collection(
    name="basic_demo",
    configuration=vector_config,
    embedding_function=None
)

print("④ Collection 创建成功")
print("Collection 向量维度：", collection.dimension)
print("Collection Embedding Function：", collection.embedding_function)


# ============================================================
# 5. 准备三条教学数据
# ============================================================

ids = [
    "apple",
    "banana",
    "database"
]

documents = [
    "苹果是一种水果。",
    "香蕉是一种水果。",
    "数据库用于存储和管理数据。"
]

metadatas = [
    {
        "category": "fruit",
        "score": 95
    },
    {
        "category": "fruit",
        "score": 90
    },
    {
        "category": "technology",
        "score": 98
    }
]


# ============================================================
# 6. 人工构造三个 3 维向量
# ============================================================

embeddings = [
    [1.00, 0.00, 0.00],
    [0.95, 0.05, 0.00],
    [0.00, 1.00, 0.00]
]

print("⑤ 教学数据准备完成")
print("apple 向量维度：", len(embeddings[0]))


# ============================================================
# 7. 插入数据
# ============================================================

collection.add(
    ids=ids,
    documents=documents,
    metadatas=metadatas,
    embeddings=embeddings
)

# 刷新向量索引，使刚加入的数据可以参与搜索。
collection.refresh_index()

print("⑥ 数据插入完成")
print("当前数据数量：", collection.count())


# ============================================================
# 8. 按 ID 查询
# ============================================================

apple = collection.get(
    ids="apple",
    include=[
        "documents",
        "metadatas"
    ]
)

print("\n⑦ 按 ID 查询 apple")
print("ID：", apple["ids"])
print("文本：", apple["documents"])
print("元数据：", apple["metadatas"])


# ============================================================
# 9. 按 metadata 过滤
# ============================================================

fruits = collection.get(
    where={
        "category": {
            "$eq": "fruit"
        }
    },
    limit=10,
    include=[
        "documents",
        "metadatas"
    ]
)

print("\n⑧ 查询 category = fruit 的数据")

for i in range(len(fruits["ids"])):
    print(
        fruits["ids"][i],
        "|",
        fruits["documents"][i],
        "|",
        fruits["metadatas"][i]
    )


# ============================================================
# 10. 第一次向量相似度查询
# ============================================================

query_vector = [
    1.00,
    0.00,
    0.00
]

results = collection.query(
    query_embeddings=query_vector,
    n_results=3,
    include=[
        "documents",
        "metadatas",
        "distances"
    ]
)

print("\n⑨ 向量查询结果")

for i in range(len(results["ids"][0])):
    print(
        f"第 {i + 1} 名：",
        results["ids"][0][i],
        "|",
        results["documents"][0][i],
        "| distance =",
        results["distances"][0][i]
    )


# ============================================================
# 11. 修改 apple 的 metadata
# ============================================================

collection.update(
    ids="apple",
    metadatas={
        "category": "fruit",
        "score": 100,
        "color": "red"
    }
)

updated_apple = collection.get(
    ids="apple",
    include=[
        "documents",
        "metadatas"
    ]
)

print("\n⑩ 修改 apple 后")
print(updated_apple)


# ============================================================
# 12. 使用 upsert 插入 orange
# ============================================================

collection.upsert(
    ids="orange",
    documents="橙子是一种水果。",
    metadatas={
        "category": "fruit",
        "score": 88
    },
    embeddings=[
        0.90,
        0.10,
        0.00
    ]
)

collection.refresh_index()

print("\n⑪ 插入 orange 后")
print("当前数据数量：", collection.count())


# ============================================================
# 13. 删除 database
# ============================================================

collection.delete(
    ids="database"
)

print("\n⑫ 删除 database 后")
print("当前数据数量：", collection.count())


# ============================================================
# 14. 查看最终剩余数据
# ============================================================

final_data = collection.get(
    limit=10,
    include=[
        "documents",
        "metadatas"
    ]
)

print("\n⑬ 最终剩余数据")

for i in range(len(final_data["ids"])):
    print(
        final_data["ids"][i],
        "|",
        final_data["documents"][i],
        "|",
        final_data["metadatas"][i]
    )


# ============================================================
# 15. 实验结束
# ============================================================

print("\n实验0执行完成。")
