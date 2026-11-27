from pathlib import Path
import gc, json, time
import numpy as np
import pyseekdb
from sentence_transformers import SentenceTransformer

MODEL=Path.home()/'seekdb-labs'/'models'/'bge-small-zh-v1.5'
queries=json.loads(Path('./data/semantic_queries.json').read_text(encoding='utf-8'))
qrels=json.loads(Path('./data/semantic_qrels.json').read_text(encoding='utf-8'))
corpus=json.loads(Path('./data/semantic_corpus.json').read_text(encoding='utf-8'))
hard={x['source_query_id']:x['id'] for x in corpus if x['role']=='hard_negative'}
inst='为这个句子生成表示以用于检索相关文章：'
model=SentenceTransformer(str(MODEL),device='cpu',local_files_only=True)
qvec=model.encode([inst+x['text'] for x in queries],batch_size=20,show_progress_bar=True,normalize_embeddings=True,convert_to_numpy=True).astype(np.float32)
client=pyseekdb.Client(path='./seekdb_lab3.db',database='lab3')
col=client.get_collection(name='semantic_passages',embedding_function=None)
Ks=[1,3,5,10]; rs={k:0 for k in Ks}; hs={k:0 for k in Ks}; rr_sum=0
hn_top10=0; hn_ranks=[]; hn_before=0; per=[]
t0=time.perf_counter()
for i,q in enumerate(queries):
    gold=set(qrels[q['id']]['relevant_ids'])
    r=col.query(query_embeddings=qvec[i].tolist(),n_results=10,include=['documents','metadatas','distances'])
    ids=r['ids'][0]
    gr=[rank for rank,pid in enumerate(ids,1) if pid in gold]
    first=min(gr) if gr else None; rr=0 if first is None else 1/first; rr_sum+=rr
    metrics={}
    for k in Ks:
        rv=len(set(ids[:k])&gold)/len(gold); hv=int(any(x in gold for x in ids[:k])); rs[k]+=rv; hs[k]+=hv
        metrics[f'recall_at_{k}']=rv; metrics[f'hit_at_{k}']=hv
    hnr=ids.index(hard[q['id']])+1 if hard[q['id']] in ids else None
    if hnr:
        hn_top10+=1; hn_ranks.append(hnr)
        if first is None or hnr<first: hn_before+=1
    print(f"{q['id']} | GoldRanks={str(gr):10s} | R@5={metrics['recall_at_5']:.2f} | RR={rr:.3f} | HardNegRank={hnr}")
    per.append({'query_id':q['id'],'query_text':q['text'],'gold_ranks':gr,'first_gold_rank':first,'hard_negative_rank':hnr,'metrics':{**metrics,'reciprocal_rank_at_10':rr},'results':[{'rank':j+1,'id':pid} for j,pid in enumerate(ids)]})
t1=time.perf_counter()
overall={}
for k in Ks: overall[f'recall_at_{k}']=rs[k]/20; overall[f'hit_at_{k}']=hs[k]/20
overall['mrr_at_10']=rr_sum/20
print('整体指标：',overall)
print('Hard Negative Top-10率：',hn_top10/20,'平均排名：',sum(hn_ranks)/len(hn_ranks),'排在首个Gold前：',hn_before)
out={'overall_metrics':overall,'hard_negative_analysis':{'top10_count':hn_top10,'top10_rate':hn_top10/20,'before_first_gold_count':hn_before,'average_rank_when_retrieved':sum(hn_ranks)/len(hn_ranks)},'timing':{'seekdb_search_total_seconds':t1-t0,'seekdb_search_average_seconds':(t1-t0)/20},'per_query_results':per}
Path('./output').mkdir(exist_ok=True)
Path('./output/semantic_retrieval_evaluation.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
del col,client,model; gc.collect()
