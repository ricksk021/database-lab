from pathlib import Path
import gc, json, shutil, time
import numpy as np
import pyseekdb
from pyseekdb import HNSWConfiguration
from sentence_transformers import SentenceTransformer

MODEL_PATH=Path.home()/'seekdb-labs'/'models'/'bge-small-zh-v1.5'
CORPUS_PATH=Path('./data/semantic_corpus.json')
DB_PATH=Path('./seekdb_lab3.db')
DATABASE_NAME='lab3'; COLLECTION_NAME='semantic_passages'; DIM=512
corpus=json.loads(CORPUS_PATH.read_text(encoding='utf-8'))
ids=[x['id'] for x in corpus]
docs=[x['text'] for x in corpus]
metas=[{k:x[k] for k in ['domain','topic','role','source_query_id']} for x in corpus]

model=SentenceTransformer(str(MODEL_PATH),device='cpu',local_files_only=True)
t0=time.perf_counter()
emb=model.encode(docs,batch_size=32,show_progress_bar=True,normalize_embeddings=True,convert_to_numpy=True).astype(np.float32)
t1=time.perf_counter()
print('向量矩阵形状：',emb.shape)
print('最小/最大/平均范数：',np.linalg.norm(emb,axis=1).min(),np.linalg.norm(emb,axis=1).max(),np.linalg.norm(emb,axis=1).mean())
assert emb.shape==(100,512)

if DB_PATH.exists():
    shutil.rmtree(DB_PATH) if DB_PATH.is_dir() else DB_PATH.unlink()
admin=pyseekdb.AdminClient(path=str(DB_PATH)); admin.create_database(DATABASE_NAME)
del admin; gc.collect()
client=pyseekdb.Client(path=str(DB_PATH),database=DATABASE_NAME)
config=HNSWConfiguration(dimension=512,distance='l2')
collection=client.create_collection(name=COLLECTION_NAME,configuration=config,embedding_function=None)
print('Collection向量维度：',collection.dimension)

t2=time.perf_counter()
collection.add(ids=ids,documents=docs,embeddings=emb.tolist(),metadatas=metas)
t3=time.perf_counter()
collection.refresh_index(); t4=time.perf_counter()
print('Collection记录数量：',collection.count())
stored=collection.get(ids=[ids[0]],include=['documents','metadatas','embeddings'])
sv=np.array(stored['embeddings'][0],dtype=np.float32)
assert sv.shape==(512,) and np.allclose(sv,emb[0],atol=1e-5)
print('Embedding耗时：',t1-t0)
print('SeekDB写入耗时：',t3-t2)
print('refresh_index耗时：',t4-t3)
print('第一条记录完整性检查成功')
del collection,client,model; gc.collect()
