from pathlib import Path
import platform, sys
from importlib.metadata import version
import torch, pyseekdb, sentence_transformers

print('=' * 60)
print('SeekDB 实验3：中文语义查询环境检查')
print('=' * 60)
print('操作系统：', platform.system())
print('Python版本：', sys.version)
print('Python位置：', sys.executable)

print('\n① Python包版本')
for package in ['pyseekdb','sentence-transformers','torch','transformers','numpy']:
    try:
        print(f'{package}: {version(package)}')
    except Exception as exc:
        print(f'{package}: 未正确安装', exc)

print('\n② PyTorch检查')
print('PyTorch版本：', torch.__version__)
try:
    cuda_available = torch.cuda.is_available()
except Exception as exc:
    cuda_available = False
    print('CUDA检查出现提示：', exc)
print('CUDA是否可用：', cuda_available)
print('实验3将使用 GPU。' if cuda_available else '实验3将使用 CPU。')

print('\n③ SeekDB检查')
print('pyseekdb模块位置：', pyseekdb.__file__)
print('\n④ Sentence Transformers检查')
print('sentence_transformers模块位置：', sentence_transformers.__file__)

MODEL_PATH = Path.home() / 'seekdb-labs' / 'models' / 'bge-small-zh-v1.5'
print('\n⑤ 本地BGE模型检查')
print('模型目录：', MODEL_PATH)
if not MODEL_PATH.exists():
    raise FileNotFoundError(f'找不到本地 BGE 模型：{MODEL_PATH}')
files = sorted(p.name for p in MODEL_PATH.iterdir())
print('BGE模型目录存在：True')
print('模型目录文件数量：', len(files))
print('前10个文件/目录：')
for name in files[:10]: print(' ', name)

print('\n⑥ BGE关键文件检查')
for name in ['config.json','modules.json','sentence_bert_config.json','tokenizer.json','tokenizer_config.json']:
    print(f'{name}:', (MODEL_PATH / name).exists())

print('\n' + '=' * 60)
print('实验3环境检查总结')
print('=' * 60)
print('Python：正常')
print('pyseekdb：正常')
print('sentence-transformers：正常')
print('PyTorch：正常')
print('本地BGE模型：已找到')
print('运行设备：', 'GPU' if cuda_available else 'CPU')
print('\n' + '=' * 60)
print('实验3环境检查结束')
print('=' * 60)
