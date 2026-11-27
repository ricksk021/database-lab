from pathlib import Path
from collections import Counter
import json, math, re
C=json.loads(Path('./data/semantic_corpus.json').read_text(encoding='utf-8'))
R=json.loads(Path('./data/semantic_qrels.json').read_text(encoding='utf-8'))
S=json.loads(Path('./output/paraphrase_query_evaluation.json').read_text(encoding='utf-8'))

def norm_text(s): return re.sub(r'[^0-9a-z\u4e00-\u9fff]+','',s.lower())
def ngrams(s):
    s=norm_text(s); out=[]
    for n in [2,3]: out += [s[i:i+n] for i in range(max(0,len(s)-n+1))]
    return out or ([s] if s else [])
def tf(c): return 0 if c<=0 else 1+math.log(c)
def vec(tokens,idf,unseen):
    return {t:tf(c)*idf.get(t,unseen) for t,c in Counter(tokens).items()}
def vnorm(v): return math.sqrt(sum(x*x for x in v.values()))
def cosine(a,na,b,nb):
    if not na or not nb: return 0.0
    if len(a)>len(b): a,b=b,a
    return sum(x*b.get(t,0) for t,x in a.items())/(na*nb)

dtokens=[ngrams(x['text']) for x in C]; df=Counter()
for ts in dtokens:
    for t in set(ts): df[t]+=1
N=len(C); idf={t:math.log((N+1)/(d+1))+1 for t,d in df.items()}; unseen=math.log(N+1)+1
dvec=[]; dnorm=[]
for ts in dtokens:
    v=vec(ts,idf,unseen); dvec.append(v); dnorm.append(vnorm(v))
variants=['original','colloquial','semantic_rewrite']; Ks=[1,3,5,10]
stats={v:{'n':0,'r':{k:0 for k in Ks},'h':{k:0 for k in Ks},'rr':0} for v in variants}; results=[]
for s in S['per_query_results']:
    qv=vec(ngrams(s['query_text']),idf,unseen); qn=vnorm(qv)
    scored=sorted([(C[i]['id'],cosine(qv,qn,dvec[i],dnorm[i])) for i in range(N)],key=lambda x:(-x[1],x[0]))[:10]
    ids=[x[0] for x in scored]; gold=set(R[s['base_query_id']]['relevant_ids']); gr=[r for r,p in enumerate(ids,1) if p in gold]; first=min(gr) if gr else None; rr=0 if first is None else 1/first
    st=stats[s['variant']]; st['n']+=1; st['rr']+=rr; m={}
    for k in Ks:
        rv=len(set(ids[:k])&gold)/len(gold); hv=int(any(x in gold for x in ids[:k])); st['r'][k]+=rv; st['h'][k]+=hv; m[f'recall_at_{k}']=rv; m[f'hit_at_{k}']=hv
    results.append({'base_query_id':s['base_query_id'],'variant':s['variant'],'query_text':s['query_text'],'gold_ids':list(gold),'gold_ranks':gr,'first_gold_rank':first,'reciprocal_rank_at_10':rr,'metrics':m,'top10_ids':ids,'top10_scores':[x[1] for x in scored]})
lex={}
for v in variants:
    st=stats[v]; lex[v]={}
    for k in Ks: lex[v][f'recall_at_{k}']=st['r'][k]/st['n']; lex[v][f'hit_at_{k}']=st['h'][k]/st['n']
    lex[v]['mrr_at_10']=st['rr']/st['n']
sem=S['variant_metrics']; sb=lb=same=sonly=lonly=0
sidx={(x['base_query_id'],x['variant']):x for x in S['per_query_results']}; lidx={(x['base_query_id'],x['variant']):x for x in results}
for key in sidx:
    sr=sidx[key]['first_gold_rank'] or 11; lr=lidx[key]['first_gold_rank'] or 11
    if sr<lr: sb+=1
    elif lr<sr: lb+=1
    else: same+=1
    gold=set(sidx[key]['gold_ids']); sh=sidx[key]['top10_ids'][0] in gold; lh=lidx[key]['top10_ids'][0] in gold
    sonly += int(sh and not lh); lonly += int(lh and not sh)
print('Lexical：',lex); print('Semantic：',sem)
out={'lexical_variant_metrics':lex,'semantic_variant_metrics':sem,'comparison':{'semantic_better_first_gold_rank_count':sb,'lexical_better_first_gold_rank_count':lb,'same_first_gold_rank_count':same,'semantic_top1_only_success_count':sonly,'lexical_top1_only_success_count':lonly},'lexical_per_query_results':results}
Path('./output/keyword_vs_semantic_evaluation.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
