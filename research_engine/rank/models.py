"""CPU ONNX embedding + cross-encoder reranker via fastembed. Lazy-loaded; return None if unavailable."""

from __future__ import annotations

import logging
import threading

import numpy as np

from .. import paths

log = logging.getLogger(__name__)


class Embedder:
    def __init__(self, model: str = "BAAI/bge-small-en-v1.5", enabled: bool = True):
        self.model_name = model
        self.enabled = enabled
        self._model = None
        self._failed: str | None = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is not None or self._failed or not self.enabled:
            return self._model
        with self._lock:
            if self._model is None and not self._failed:
                try:
                    from fastembed import TextEmbedding

                    self._model = TextEmbedding(self.model_name, cache_dir=str(paths.models_dir()))
                except Exception as exc:
                    self._failed = f"{type(exc).__name__}: {exc}"
                    log.warning("embedder unavailable: %s", self._failed)
        return self._model

    @property
    def available(self) -> bool:
        return self._load() is not None

    def embed(self, texts: list[str]) -> np.ndarray | None:
        model = self._load()
        if model is None or not texts:
            return None
        with self._lock:
            vecs = np.array(list(model.embed([t[:2000] for t in texts], batch_size=32)), dtype=np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        return vecs / np.maximum(norms, 1e-9)

    def embed_query(self, text: str) -> np.ndarray | None:
        model = self._load()
        if model is None:
            return None
        with self._lock:
            vec = np.array(list(model.query_embed([text])), dtype=np.float32)[0]
        return vec / max(float(np.linalg.norm(vec)), 1e-9)


class Reranker:
    def __init__(self, model: str = "Xenova/ms-marco-MiniLM-L-6-v2", enabled: bool = True):
        self.model_name = model
        self.enabled = enabled
        self._model = None
        self._failed: str | None = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is not None or self._failed or not self.enabled:
            return self._model
        with self._lock:
            if self._model is None and not self._failed:
                try:
                    from fastembed.rerank.cross_encoder import TextCrossEncoder

                    self._model = TextCrossEncoder(self.model_name, cache_dir=str(paths.models_dir()))
                except Exception as exc:
                    self._failed = f"{type(exc).__name__}: {exc}"
                    log.warning("reranker unavailable: %s", self._failed)
        return self._model

    @property
    def available(self) -> bool:
        return self._load() is not None

    def score(self, query: str, texts: list[str]) -> list[float] | None:
        model = self._load()
        if model is None or not texts:
            return None
        with self._lock:
            return [float(s) for s in model.rerank(query, [t[:2000] for t in texts], batch_size=16)]
