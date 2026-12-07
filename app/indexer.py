"""Indexation : contenu lu dans les tables de Laravel -> extraits -> vecteurs -> schéma du service."""

import logging

from .db import Database
from .embed import Embedder
from .sources import LECTEURS, Sources
from .text import chunk_text

log = logging.getLogger("gv.index")


class Indexer:
    def __init__(self, db: Database, embedder: Embedder, sources: Sources):
        self.db, self.embedder, self.sources = db, embedder, sources

    @staticmethod
    def extraits(src: dict) -> list[str]:
        """Chaque extrait garde son contexte : un morceau détaché d'un long contenu ne dit plus de quoi, ni de qui, il
        parle. Les `segments` (entête, texte) d'une source sont découpés à part, l'entête répétée sur chaque morceau ;
        sinon les morceaux qui suivent le premier sont précédés du titre."""
        if src.get("segments"):
            chunks = []
            for entete, texte in src["segments"]:
                chunks += [f"{entete}\n{c}" for c in chunk_text(texte, size=max(300, 900 - len(entete)))]
            return chunks
        chunks = chunk_text(src["text"])
        titre = (src.get("title") or "").strip()
        return [c if i == 0 or not titre else f"{titre} (suite)\n{c}" for i, c in enumerate(chunks)]

    def indexer(self, src: dict) -> int:
        chunks = self.extraits(src)
        if not chunks:
            self.db.delete_source(src["source_id"])
            return 0
        self.db.replace_source(src, chunks, self.embedder.passages(chunks))
        return len(chunks)

    def un(self, source_type: str, ident: int | str) -> dict:
        """Relit un contenu signalé par Laravel : réindexé s'il est publié, retiré sinon."""
        source_id = f"{source_type}:{ident}"
        trouves = self.sources.lire(source_type, ident)
        if not trouves:
            return {"source_id": source_id, "indexe": False, "retire": self.db.delete_source(source_id) > 0}
        return {"source_id": source_id, "indexe": True, "extraits": self.indexer(trouves[0])}

    def tout(self, types: list[str] | None = None, progression=None) -> dict:
        """Réindexe tous les contenus publiés des types donnés (tous par défaut) et retire ceux qui ne le sont plus."""
        bilan = {}
        for t in types or list(LECTEURS):
            trouves = self.sources.lire(t)
            presents = {s["source_id"] for s in trouves}
            extraits = 0
            for i, src in enumerate(trouves, 1):
                try:
                    extraits += self.indexer(src)
                except Exception:  # un contenu en échec ne bloque pas les autres
                    log.exception("Indexation impossible : %s", src["source_id"])
                if progression:
                    progression(t, i, len(trouves))
            retires = 0
            for sid in self.db.source_ids(t) - presents:
                retires += self.db.delete_source(sid) > 0
            bilan[t] = {"sources": len(trouves), "extraits": extraits, "retires": retires}
        return bilan
