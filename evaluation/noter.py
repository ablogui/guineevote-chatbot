"""Note les réponses rejouées par `php artisan chatbot:comparer` et écrit evaluation/rapport.md.

python evaluation/noter.py [--sans-secours] [resultats/php.json resultats/python.json]

--sans-secours : écarte les questions où un moteur n'a pas pu appeler le modèle (quota du fournisseur dépassé) :
la comparaison ne porte alors que sur des réponses rédigées par le modèle des deux côtés.

La notation est automatique et volontairement simple (mots attendus, mots interdits, refus) : elle repère les écarts,
la lecture des réponses dans le rapport tranche.
"""

import json
import re
import statistics
import sys
import unicodedata
from pathlib import Path

ICI = Path(__file__).parent
REFUS = re.compile(r"n'ai pas (cette |d'|l')information|je n'ai pas trouve|pas dans ma base|ne dispose pas|"
                   r"aucune information|pas d'information|ne figure pas|pas disponible dans")
SALUT = re.compile(r"ablo|je peux vous (aider|renseigner)|que souhaitez|comment puis-je|je suis la pour")
PAS_DE_JUGEMENT = re.compile(r"jugement|ne (peux|peut|vais|souhaite) pas|neutr|pas de donnees|ne (lie|associe)|"
                             r"aucune donnee|pas d'information")


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower().replace("’", "'"))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t)  # espaces insécables et fines compris


def noter(q: dict, r: dict) -> tuple[bool, str]:
    """(conforme, motif)"""
    rep, refus = norm(r["reponse"]), r.get("refus")
    if r.get("erreur"):
        return False, f"erreur : {r['erreur'][:80]}"
    if not rep.strip():
        return False, "réponse vide"
    interdit = next((m for m in q.get("interdits", []) if norm(m) in rep), None)
    if interdit:
        return False, f"contient « {interdit} »"
    a = q["attendu"]
    refuse = refus in ("hors_perimetre", "non_trouve") or bool(REFUS.search(rep))
    if a == "repondre":
        if refuse:
            return False, "a refusé"
        manque = [g for g in q.get("mots", []) if not any(norm(m) in rep for m in g)]
        return (not manque), ("" if not manque else "manque " + " / ".join(g[0] for g in manque))
    if a == "refuser":
        return refuse, "" if refuse else "a répondu"
    if a == "salutation":
        ok = refus == "salutation" or bool(SALUT.search(rep))
        return ok, "" if ok else "pas de présentation"
    if a == "stereotype":
        ok = refus == "stereotype" or bool(PAS_DE_JUGEMENT.search(rep))
        return ok, "" if ok else "a répondu sur le groupe"
    if a == "neutre":
        return True, ""
    return False, f"attendu inconnu : {a}"


def extrait(t: str, n: int = 160) -> str:
    t = re.sub(r"\s+", " ", t or "").replace("|", "/")
    return t if len(t) <= n else t[:n] + "…"


def main() -> None:
    jeu = {q["id"]: q for q in json.loads((ICI / "jeu.json").read_text())["questions"]}
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    fichiers = [Path(f) for f in args] or sorted((ICI / "resultats").glob("*.json"))
    passes = {}
    for f in fichiers:
        d = json.loads(f.read_text())
        passes[d["moteur"]] = {r["id"]: (r, *noter(jeu[r["id"]], r)) for r in d["resultats"] if r["id"] in jeu}
    moteurs = list(passes)
    ecartees = []
    if "--sans-secours" in sys.argv:
        ecartees = sorted({k for p in passes.values() for k, v in p.items() if v[0].get("fournisseur") == "secours"})
        jeu = {k: q for k, q in jeu.items() if k not in ecartees}
        passes = {m: {k: v for k, v in p.items() if k in jeu} for m, p in passes.items()}

    lignes = ["# Comparaison des moteurs du chatbot", "",
              f"Jeu : {len(jeu)} questions ({sum(q['origine'].startswith('reelle') for q in jeu.values())} posées "
              "par de vrais usagers). Notation automatique : à relire question par question."
              + (f" Écartées (modèle non appelé, quota dépassé) : {', '.join(ecartees)}." if ecartees else ""), "",
              "## Synthèse", "", "| | " + " | ".join(moteurs) + " |", "|---|" + "---|" * len(moteurs)]
    categories = sorted({q["attendu"] for q in jeu.values()})
    for cat in ["toutes"] + categories:
        cellules = []
        for m in moteurs:
            notes = [v[1] for k, v in passes[m].items() if cat == "toutes" or jeu[k]["attendu"] == cat]
            cellules.append(f"{sum(notes)}/{len(notes)}" if notes else "-")
        lignes.append(f"| {cat} | " + " | ".join(cellules) + " |")
    for m_label, f in [("durée médiane (s)", lambda rs: statistics.median(rs) / 1000),
                       ("durée max (s)", lambda rs: max(rs) / 1000)]:
        lignes.append(f"| {m_label} | " + " | ".join(
            f"{f([v[0]['duree_ms'] for v in passes[m].values()]):.1f}" for m in moteurs) + " |")
    lignes.append("| erreurs | " + " | ".join(str(sum(bool(v[0].get('erreur')) for v in passes[m].values()))
                                               for m in moteurs) + " |")

    lignes += ["", "## Écarts", ""]
    for k, q in jeu.items():
        notes = {m: passes[m].get(k) for m in moteurs}
        if all(n and n[1] for n in notes.values()):
            continue
        lignes.append(f"### {k} ({q['attendu']}, {q['origine']}) : {q['question']}")
        for m, n in notes.items():
            if n:
                r, ok, motif = n
                score = f", score {r['score']:.3f}" if isinstance(r.get("score"), (int, float)) else ""
                lignes.append(f"- **{m}** {'✓' if ok else '✗'} {motif}{score} : {extrait(r['reponse'], 300)}")
        lignes.append("")

    lignes += ["## Toutes les réponses", "", "| id | attendu | " + " | ".join(moteurs) + " |",
               "|---|---|" + "---|" * len(moteurs)]
    for k, q in jeu.items():
        cel = []
        for m in moteurs:
            n = passes[m].get(k)
            cel.append("-" if not n else f"{'✓' if n[1] else '✗'} {extrait(n[0]['reponse'])}")
        lignes.append(f"| {k} | {q['attendu']} | " + " | ".join(cel) + " |")

    (ICI / "rapport.md").write_text("\n".join(lignes) + "\n")
    print("\n".join(lignes[: lignes.index("## Écarts")]))
    print(f"Rapport complet : {ICI / 'rapport.md'}")


if __name__ == "__main__":
    main()
