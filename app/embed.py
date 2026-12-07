"""Vectorisation : multilingual-e5-large en local (fastembed, ONNX, CPU). Rien ne sort du serveur."""

import threading

from .config import Settings


class Embedder:
    def __init__(self, settings: Settings):
        self.s = settings
        self._model = None
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return self.s.embed_model

    def _local(self):
        with self._lock:
            if self._model is None:
                from fastembed import TextEmbedding

                self._model = TextEmbedding(self.s.embed_model, cache_dir=self.s.model_cache, threads=2)
        return self._model

    def warmup(self) -> None:
        self._local()

    def _embed(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._local().embed(texts, batch_size=8)]

    # e5 attend des préfixes distincts pour les requêtes et les passages.
    def passages(self, texts: list[str]) -> list[list[float]]:
        return self._embed([f"passage: {t}" for t in texts])

    def query(self, text: str) -> list[float]:
        return self._embed([f"query: {text}"])[0]
