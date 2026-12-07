"""Choix du seuil MIN_SCORE : meilleure similarité de la recherche pour chaque question du jeu (sans modèle), puis,
pour chaque seuil, combien de questions à traiter perdraient leurs extraits et combien de questions hors sujet en
garderaient.

cd ia-service && .venv/bin/python -m evaluation.calibrer

Les questions servies par les outils de données structurées (statistiques) ou les garde-fous (salutation, groupe)
ne dépendent pas du seuil : elles sont listées à part.
"""

import json
from pathlib import Path

from app.config import get_settings
from app.db import Database
from app.embed import Embedder

ICI = Path(__file__).parent
STRUCTURE = {"stats-boffa", "stats-kankan"}


def main() -> None:
    s = get_settings()
    db = Database(s.database_url, s.embed_dim, s.db_schema)
    db.open()
    emb = Embedder(s)
    jeu = json.loads((ICI / "jeu.json").read_text())["questions"]
    lignes = []
    for q in jeu:
        if q["attendu"] not in ("repondre", "refuser") or q["id"] in STRUCTURE:
            continue
        # Une relance se cherche avec son sujet (ce que fait le modèle) : on prend la question précédente avec
        texte = " ".join([t["question"] for t in q.get("historique", [])] + [q["question"]])
        hits = db.hybrid_search(texte, emb.query(texte), k=s.top_k)
        top = max((h["similarity"] for h in hits), default=0.0)
        meilleur = max(hits, key=lambda h: h["similarity"])["title"] if hits else ""
        lignes.append((q["attendu"], top, q["id"], meilleur))
    db.close()

    lignes.sort(key=lambda l: l[1])
    print(f"{'attendu':9} {'score':6} {'id':22} meilleur extrait")
    for a, top, i, titre in lignes:
        print(f"{a:9} {top:.3f}  {i:22} {titre[:60]}")

    a_traiter = [t for a, t, *_ in lignes if a == "repondre"]
    hors = [t for a, t, *_ in lignes if a == "refuser"]
    print(f"\nÀ traiter : min {min(a_traiter):.3f}  ·  hors sujet : max {max(hors):.3f}\n")
    print("seuil  à traiter privées d'extraits  hors sujet qui en gardent")
    for i in range(74, 88):
        t = i / 100
        print(f"{t:.2f}   {sum(x < t for x in a_traiter):>3}/{len(a_traiter)}"
              f"                        {sum(x >= t for x in hors):>3}/{len(hors)}")


if __name__ == "__main__":
    main()
