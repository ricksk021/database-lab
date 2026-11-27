from pathlib import Path
import time
import numpy as np
from sentence_transformers import SentenceTransformer

MODEL_PATH = Path.home() / 'seekdb-labs' / 'models' / 'bge-small-zh-v1.5'
DEVICE = 'cpu'
QUERY_INSTRUCTION = '为这个句子生成表示以用于检索相关文章：'
QUERY = '我忘记登录密码了，应该怎么办？'
PASSAGES = [
    ('A','如果用户遗失账户口令，可以通过绑定手机号验证身份后重新设置。'),
    ('B','登录密码至少需要8位字符，建议同时包含字母和数字。'),
    ('C','账户连续多次输入错误密码后可能被暂时锁定，可联系客服处理。'),
    ('D','用户可以在个人资料页面上传新的头像图片。'),
]

print('=' * 70)
print('实验3：中文语义相似度演示')
print('=' * 70)
model = SentenceTransformer(str(MODEL_PATH), device=DEVICE, local_files_only=True)
q_text = QUERY_INSTRUCTION + QUERY
q = model.encode([q_text], normalize_embeddings=True, convert_to_numpy=True)
p = model.encode([x[1] for x in PASSAGES], normalize_embeddings=True, convert_to_numpy=True)

print('Query向量形状：', q.shape)
print('Passage向量矩阵形状：', p.shape)
print('Query向量范数：', np.linalg.norm(q[0]))
print('Passage向量范数：', np.linalg.norm(p, axis=1))

cos = p @ q[0]
l2 = np.linalg.norm(p - q[0], axis=1)
for i,(pid,text) in enumerate(PASSAGES):
    print(f'Passage {pid}: Cosine={cos[i]:.6f}, L2={l2[i]:.6f} | {text}')

cos_order = np.argsort(-cos)
l2_order = np.argsort(l2)
print('\nCosine排序：', [PASSAGES[i][0] for i in cos_order])
print('L2排序：', [PASSAGES[i][0] for i in l2_order])
print('两种排序是否完全一致：', np.array_equal(cos_order,l2_order))
print('L2² = 2 - 2 × Cosine：', np.allclose(l2**2, 2-2*cos, atol=1e-5))
print('Top-1：', PASSAGES[cos_order[0]][0])
