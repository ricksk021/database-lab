"""本地 BGE 中文检索模型封装（与实验3 完全同源）。

- 模型：bge-small-zh-v1.5，512 维，CPU 推理，local_files_only=True
- Query 需要加检索指令前缀，Passage 不加（BAAI 模型卡推荐做法，实验3 也是如此）
- 所有向量 normalize_embeddings=True，因此 l2_distance 与 cosine 排序等价
"""

from __future__ import annotations

import threading

import numpy as np

from .config import settings

_model = None
_lock = threading.Lock()


def get_model():
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                from sentence_transformers import SentenceTransformer

                _model = SentenceTransformer(
                    str(settings.model_path), device="cpu", local_files_only=True
                )
    return _model


def encode_passages(texts: list[str], batch_size: int = 32) -> np.ndarray:
    model = get_model()
    emb = model.encode(
        texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
    return emb.astype(np.float32)


def encode_query(query: str) -> np.ndarray:
    model = get_model()
    emb = model.encode(
        [settings.query_instruction + query],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
    return emb.astype(np.float32)[0]


def dimension() -> int:
    model = get_model()
    # sentence-transformers 6.x 把方法改名了，两种都兼容
    getter = getattr(model, "get_embedding_dimension", None) or getattr(
        model, "get_sentence_embedding_dimension"
    )
    return int(getter())
