"""embedding：懒加载 BGE 中文小模型，CPU 推理。"""
from __future__ import annotations

import threading

from shared.config import get_settings

_model = None
_lock = threading.Lock()


def _get_model():
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                from sentence_transformers import SentenceTransformer

                s = get_settings()
                # 依赖 HF_HOME 指向挂载的缓存根目录（其下有 hub/models--*）
                _model = SentenceTransformer(s.embedding_model, device="cpu")
    return _model


def encode(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    vecs = _get_model().encode(texts, normalize_embeddings=True, batch_size=8, show_progress_bar=False)
    return [v.tolist() for v in vecs]


def warm() -> None:
    """启动时预加载模型，避免首个检索请求触发 4-5s 冷加载并撞上 3s deadline。"""
    _get_model()
