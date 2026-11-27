from pathlib import Path
import json
E=json.loads(Path('./output/paraphrase_query_evaluation.json').read_text(encoding='utf-8'))
C=json.loads(Path('./data/semantic_corpus.json').read_text(encoding='utf-8'))
Q=json.loads(Path('./data/semantic_queries.json').read_text(encoding='utf-8'))
cb={x['id']:x for x in C}; qb={x['id']:x for x in Q}
by={}
for x in E['per_query_results']: by.setdefault(x['base_query_id'],{})[x['variant']]=x
hn={x['source_query_id']:x['id'] for x in C if x['role']=='hard_negative'}
miss=[]
for qid in sorted(qb):
    x=by[qid]['semantic_rewrite']; gold=set(x['gold_ids']); top1=x['top10_ids'][0]
    if top1 not in gold:
        p=cb[top1]
        miss.append({'query_id':qid,'original_query':qb[qid]['text'],'rewrite_query':x['query_text'],'gold_ranks':x['gold_ranks'],'top1_id':top1,'top1_text':p['text'],'top1_role':p['role'],'top1_source_query_id':p['source_query_id'],'is_own_hard_negative':top1==hn[qid]})
        print('\n',qid,'GoldRanks=',x['gold_ranks']); print('错误Top-1：',top1,p['role'],p['text'])
sem_r3=[{'query_id':qid,'gold_ranks':by[qid]['semantic_rewrite']['gold_ranks']} for qid in sorted(qb) if by[qid]['semantic_rewrite']['metrics']['recall_at_3']<1]
col_r5=[{'query_id':qid,'gold_ranks':by[qid]['colloquial']['gold_ranks']} for qid in sorted(qb) if by[qid]['colloquial']['metrics']['recall_at_5']<1]
print('Semantic Rewrite Top-1错误：',len(miss))
print('Semantic Rewrite Top-3未找全Gold：',len(sem_r3))
print('Colloquial Top-5未找全Gold：',len(col_r5))
roles={}
for x in miss: roles[x['top1_role']]=roles.get(x['top1_role'],0)+1
out={'summary':{'semantic_top1_miss_count':len(miss),'semantic_recall3_incomplete_count':len(sem_r3),'colloquial_recall5_incomplete_count':len(col_r5)},'semantic_top1_misses':miss,'semantic_recall3_incomplete':sem_r3,'colloquial_recall5_incomplete':col_r5,'semantic_top1_role_counts':roles}
Path('./output/semantic_error_analysis.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
