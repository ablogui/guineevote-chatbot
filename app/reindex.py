"""Réindexation complète en ligne de commande : python -m app.reindex [--type faq --type candidat ...]"""

import argparse
import logging

from .config import get_settings
from .db import Database
from .embed import Embedder
from .indexer import Indexer
from .sources import LECTEURS, Sources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--type", action="append", choices=list(LECTEURS), help="type à réindexer (tous par défaut)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    s = get_settings()
    db = Database(s.database_url, s.embed_dim, s.db_schema)
    db.open()
    try:
        embedder = Embedder(s)
        modele = db.get_meta("embed_model")
        if modele and modele != embedder.name:
            print(f"Modèle d'embeddings changé ({modele} -> {embedder.name}) : index vidé")
            db.wipe_index()
        db.set_meta("embed_model", embedder.name)

        def progression(t, i, n):
            print(f"\r{t} : {i}/{n}", end="" if i < n else "\n", flush=True)

        bilan = Indexer(db, embedder, Sources(s.source_dsn)).tout(args.type, progression)
        for t, b in bilan.items():
            print(f"{t:22} {b['sources']:5} contenus  {b['extraits']:6} extraits  {b['retires']:3} retirés")
    finally:
        db.close()


if __name__ == "__main__":
    main()
