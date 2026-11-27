from pathlib import Path
import json

def load(p): return json.loads(Path(p).read_text(encoding='utf-8'))
O=load('./output/semantic_retrieval_evaluation.json')
P=load('./output/paraphrase_query_evaluation.json')
E=load('./output/semantic_error_analysis.json')
C=load('./output/keyword_vs_semantic_evaluation.json')
corpus=load('./data/semantic_corpus.json'); cb={x['id']:x for x in corpus}
VARIANTS=['original','colloquial','semantic_rewrite']
print('Original：',O['overall_metrics'])
print('Hard Negative：',O['hard_negative_analysis'])
print('Paraphrase：',P['variant_metrics'])
print('Error Summary：',E['summary'])
print('Lexical：',C['lexical_variant_metrics'])
print('Semantic：',C['semantic_variant_metrics'])
print('Comparison：',C['comparison'])
summary={'experiment':'SeekDB Experiment 3 - Semantic Query','dataset':{'query_count':20,'passage_count':100,'gold_passages_per_query':2,'query_variants':3,'total_variant_queries':60},'original_semantic_metrics':O['overall_metrics'],'hard_negative_analysis':O['hard_negative_analysis'],'paraphrase_metrics':P['variant_metrics'],'error_summary':E['summary'],'lexical_metrics':C['lexical_variant_metrics'],'semantic_metrics_for_comparison':C['semantic_variant_metrics'],'comparison_summary':C['comparison']}
Path('./output/experiment3_final_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
md=['# SeekDB 实验3：Semantic Query 最终结果汇总','',f"- Query：20",f"- Passage：100",'', '## Original Semantic Search']
for k,v in O['overall_metrics'].items(): md.append(f'- {k}: {v:.4f}')
md += ['', '## Query 改写鲁棒性']
for variant in VARIANTS: md.append(f'- {variant}: {P["variant_metrics"][variant]}')
md += ['', '## Lexical vs Semantic', f'- comparison: {C["comparison"]}']
Path('./output/experiment3_final_summary.md').write_text('\n'.join(md),encoding='utf-8')
print('JSON汇总文件保存成功')
print('Markdown汇总文件保存成功')
print('实验3全部核心验证完成')
