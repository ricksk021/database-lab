from pathlib import Path
import gc,json,time
import numpy as np
import pyseekdb
from sentence_transformers import SentenceTransformer

PARAPHRASES={
    "q001": {
        "colloquial": "账号口令想不起来了，怎么重新进去？",
        "semantic_rewrite": "我现在无法进入自己的账户，也记不住之前设置的登录凭证，怎样恢复访问？"
    },
    "q002": {
        "colloquial": "密码试了好多次，现在账号不让登了怎么办？",
        "semantic_rewrite": "登录尝试次数过多后账户被冻结，怎样重新获得账户访问权限？"
    },
    "q003": {
        "colloquial": "东西刚到手但我不想要了，怎么退回去？",
        "semantic_rewrite": "已经收货但决定放弃购买，应该通过什么流程把商品寄回商家？"
    },
    "q004": {
        "colloquial": "我都把东西寄回去了，退款怎么还没到？",
        "semantic_rewrite": "退回的商品已经发出，但支付金额一直没有返还，需要检查什么？"
    },
    "q005": {
        "colloquial": "订单买完了，电子票据从哪儿开？",
        "semantic_rewrite": "购买完成以后需要报销凭证，怎样申请线上开具的发票？"
    },
    "q006": {
        "colloquial": "刚下完单才发现地址填错了，还能改吗？",
        "semantic_rewrite": "商品已经购买但配送信息有误，在发货之前怎样更正收件地点？"
    },
    "q007": {
        "colloquial": "手机玩一阵就烫得厉害，怎么让它凉下来？",
        "semantic_rewrite": "移动设备使用过程中温度明显升高，应采取哪些措施降低设备温度？"
    },
    "q008": {
        "colloquial": "家里Wi-Fi特别卡，我该从哪里查问题？",
        "semantic_rewrite": "家庭无线连接速度明显下降，怎样定位是信号、路由设备还是带宽占用的问题？"
    },
    "q009": {
        "colloquial": "电脑上打印机显示不在线，东西就是打不出来。",
        "semantic_rewrite": "系统无法向打印设备发送任务，并提示设备当前不可用，应该检查哪些地方？"
    },
    "q010": {
        "colloquial": "文件刚才手滑删掉了，还有机会找回来吗？",
        "semantic_rewrite": "重要资料被意外移除后，可以通过哪些位置或工具尝试恢复？"
    },
    "q011": {
        "colloquial": "刚开完的视频会议录像在哪儿看？",
        "semantic_rewrite": "在线会议已经结束，之前保存的会议视频应该到什么位置查找？"
    },
    "q012": {
        "colloquial": "网盘满了传不上东西，怎么腾位置？",
        "semantic_rewrite": "在线存储容量已经耗尽，如何释放或增加可用容量以继续保存文件？"
    },
    "q013": {
        "colloquial": "课选错了，我想把它删掉该怎么弄？",
        "semantic_rewrite": "已经加入课表的一门课程不再准备修读，应该通过什么流程取消选择？"
    },
    "q014": {
        "colloquial": "图书快到还书日期了，能不能再多借几天？",
        "semantic_rewrite": "当前借阅资料即将到期，希望延长归还期限，应如何办理？"
    },
    "q015": {
        "colloquial": "宿舍网突然断了，校园网登不上去怎么查？",
        "semantic_rewrite": "宿舍中的学校网络突然无法访问，需要从连接状态和认证信息哪些方面排查？"
    },
    "q016": {
        "colloquial": "医院号约好了但是去不了，怎么把号退掉？",
        "semantic_rewrite": "已经安排好的门诊就诊无法按时参加，应通过什么方式撤销预约？"
    },
    "q017": {
        "colloquial": "我的银行卡不知道掉哪儿了，现在最先该干嘛？",
        "semantic_rewrite": "支付卡片遗失后，为避免账户资金被他人使用，应立即采取什么措施？"
    },
    "q018": {
        "colloquial": "我这边钱扣了，可对方一直没收到，怎么办？",
        "semantic_rewrite": "付款账户已经完成扣款，但收款方迟迟没有收到资金，应该怎样查询交易状态？"
    },
    "q019": {
        "colloquial": "不坐这趟车了，已经买的票怎么退？",
        "semantic_rewrite": "出行计划取消后，未使用的铁路乘车凭证应该通过什么流程办理退款？"
    },
    "q020": {
        "colloquial": "酒店住完准备报销，住宿发票去哪儿弄？",
        "semantic_rewrite": "完成住宿并退房以后，需要报销用的住宿票据，应怎样申请开具？"
    }
}
queries=json.loads(Path('./data/semantic_queries.json').read_text(encoding='utf-8'))
qrels=json.loads(Path('./data/semantic_qrels.json').read_text(encoding='utf-8'))
variants=['original','colloquial','semantic_rewrite']; tests=[]
for q in queries:
    tests += [{'base_query_id':q['id'],'variant':'original','text':q['text']},{'base_query_id':q['id'],'variant':'colloquial','text':PARAPHRASES[q['id']]['colloquial']},{'base_query_id':q['id'],'variant':'semantic_rewrite','text':PARAPHRASES[q['id']]['semantic_rewrite']}]
inst='为这个句子生成表示以用于检索相关文章：'
model=SentenceTransformer(str(Path.home()/'seekdb-labs'/'models'/'bge-small-zh-v1.5'),device='cpu',local_files_only=True)
vec=model.encode([inst+x['text'] for x in tests],batch_size=32,show_progress_bar=True,normalize_embeddings=True,convert_to_numpy=True).astype(np.float32)
client=pyseekdb.Client(path='./seekdb_lab3.db',database='lab3'); col=client.get_collection(name='semantic_passages',embedding_function=None)
Ks=[1,3,5,10]; stats={v:{'n':0,'r':{k:0 for k in Ks},'h':{k:0 for k in Ks},'rr':0} for v in variants}; per=[]
for i,t in enumerate(tests):
    gold=set(qrels[t['base_query_id']]['relevant_ids']); ids=col.query(query_embeddings=vec[i].tolist(),n_results=10)['ids'][0]
    gr=[rank for rank,p in enumerate(ids,1) if p in gold]; first=min(gr) if gr else None; rr=0 if first is None else 1/first
    s=stats[t['variant']]; s['n']+=1; s['rr']+=rr; m={}
    for k in Ks:
        rv=len(set(ids[:k])&gold)/len(gold); hv=int(any(x in gold for x in ids[:k])); s['r'][k]+=rv; s['h'][k]+=hv; m[f'recall_at_{k}']=rv; m[f'hit_at_{k}']=hv
    if t['variant']=='semantic_rewrite': print(f"{t['base_query_id']} | GoldRanks={str(gr):10s} | R@5={m['recall_at_5']:.2f} | RR={rr:.3f}")
    per.append({**t,'gold_ids':list(gold),'gold_ranks':gr,'first_gold_rank':first,'reciprocal_rank_at_10':rr,'metrics':m,'top10_ids':ids})
metrics={}
for v in variants:
    s=stats[v]; metrics[v]={}
    for k in Ks: metrics[v][f'recall_at_{k}']=s['r'][k]/s['n']; metrics[v][f'hit_at_{k}']=s['h'][k]/s['n']
    metrics[v]['mrr_at_10']=s['rr']/s['n']
print(metrics)
fail=[x for x in per if x['variant']=='semantic_rewrite' and x['metrics']['recall_at_5']<1]
Path('./output/paraphrase_query_evaluation.json').write_text(json.dumps({'variant_metrics':metrics,'semantic_rewrite_failures':fail,'per_query_results':per},ensure_ascii=False,indent=2),encoding='utf-8')
del col,client,model; gc.collect()
