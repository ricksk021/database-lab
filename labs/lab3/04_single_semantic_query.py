from pathlib import Path
import gc, json, time
import numpy as np
import pyseekdb
from sentence_transformers import SentenceTransformer

MODEL_PATH=Path.home()/'seekdb-labs'/'models'/'bge-small-zh-v1.5'
DB_PATH=Path('./seekdb_lab3.db')
queries=json.loads(Path('./data/semantic_queries.json').read_text(encoding='utf-8'))
qrels=json.loads(Path('./data/semantic_qrels.json').read_text(encoding='utf-8'))
corpus=json.loads(Path('./data/semantic_corpus.json').read_text(encoding='utf-8'))
corpus_by_id={x['id']:x for x in corpus}
qid='q001'; q=next(x for x in queries if x['id']==qid); gold=set(qrels[qid]['relevant_ids'])
inst='为这个句子生成表示以用于检索相关文章：'
model=SentenceTransformer(str(MODEL_PATH),device='cpu',local_files_only=True)
vec=model.encode([inst+q['text']],normalize_embeddings=True,convert_to_numpy=True).astype(np.float32)
client=pyseekdb.Client(path=str(DB_PATH),database='lab3')
collection=client.get_collection(name='semantic_passages',embedding_function=None)
t0=time.perf_counter()
r=collection.query(query_embeddings=vec[0].tolist(),n_results=10,include=['documents','metadatas','distances'])
t1=time.perf_counter()
ids=r['ids'][0]; docs=r['documents'][0]; metas=r['metadatas'][0]; ds=r['distances'][0]
print('Query：',q['text']); print('查询耗时：',t1-t0)
gold_ranks=[]
for i,(pid,text,meta,d) in enumerate(zip(ids,docs,metas,ds),1):
    is_gold=pid in gold
    if is_gold: gold_ranks.append(i)
    cos=1-float(d)**2/2
    print(f'Rank {i} | {pid} | Gold={is_gold} | Role={meta["role"]} | L2={float(d):.6f} | Cos≈{cos:.6f}')
    print(text)

def recall(k): return len(set(ids[:k])&gold)/len(gold)
def hit(k): return int(any(x in gold for x in ids[:k]))
first=min(gold_ranks) if gold_ranks else None
print('Gold实际排名：',gold_ranks)
for k in [1,3,5,10]: print(f'Recall@{k}={recall(k):.4f}, Hit@{k}={hit(k)}')
print('Reciprocal Rank：',0 if first is None else 1/first)
print('Hard Negative p001_3 Rank：', ids.index('p001_3')+1 if 'p001_3' in ids else None)
Path('./output').mkdir(exist_ok=True)
Path('./output/single_semantic_query_result.json').write_text(json.dumps({'query':q,'gold_ranks':gold_ranks,'top10_ids':ids},ensure_ascii=False,indent=2),encoding='utf-8')
del collection,client,model; gc.collect()
