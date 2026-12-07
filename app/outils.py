"""Outils proposés au modèle (appel de fonctions, format OpenAI) et leur exécution pour une question.

Les extraits rendus par les outils de lecture sont numérotés à la suite ([1], [2]…) d'un appel à l'autre : le modèle
les cite, et `cited_sources` retrouve les sources réellement citées. Les deux actions (signalement, question) passent
par Laravel ; une seule de chaque par question, pour qu'une boucle du modèle ne crée pas de doublons.
"""

import json
import logging

from .laravel import Laravel, LaravelIndisponible
from .structure import Structure
from .text import redact

log = logging.getLogger("gv.outils")

TYPES_INCIDENT = ["fraude", "violence", "intimidation", "irregularite", "materiel_defectueux", "bourrage_urnes",
                  "achat_votes", "autre"]


def _fonction(nom: str, description: str, proprietes: dict, requis: list[str]) -> dict:
    return {"type": "function", "function": {"name": nom, "description": description, "parameters": {
        "type": "object", "properties": proprietes, "required": requis}}}


DEFINITIONS = [
    _fonction("chercher",
              "Cherche dans les contenus publiés par GuinéeVote : informations officielles (DGE, résultats, "
              "calendrier), candidats et programmes, comparateur des propositions, vérifications Desinfox, FAQ, "
              "textes légaux (Constitution, Code électoral), articles et actualités électorales. À utiliser avant "
              "toute réponse factuelle.",
              {"requete": {"type": "string", "description": "Question complète en français, sujet explicite"}},
              ["requete"]),
    _fonction("statistiques_electorales",
              "Cartographie électorale : électeurs inscrits, bureaux et centres de vote, part d'hommes et de femmes, "
              "pour tout le pays (sans lieu) ou pour une région, une préfecture ou une commune.",
              {"lieu": {"type": "string", "description": "Nom de la région, préfecture ou commune ; vide pour le pays"}},
              []),
    _fonction("rapports_observation",
              "Rapports d'observation des bureaux de vote publiés (participation, anomalies) et incidents publiés, "
              "pour tout le pays ou pour un lieu.",
              {"lieu": {"type": "string", "description": "Région, préfecture, localité ou centre de vote ; vide pour tout"}},
              []),
    _fonction("enregistrer_signalement",
              "Enregistre un signalement d'incident électoral. Uniquement après avoir recueilli le type, le lieu "
              "précis et la description, les avoir récapitulés à l'usager, et obtenu sa confirmation explicite.",
              {"type": {"type": "string", "enum": TYPES_INCIDENT},
               "lieu": {"type": "string", "description": "Lieu précis : bureau ou centre de vote, quartier, ville"},
               "description": {"type": "string", "description": "Ce qui s'est passé, avec les mots de l'usager"},
               "urgence": {"type": "string", "enum": ["high", "medium", "low"]}},
              ["type", "lieu", "description"]),
    _fonction("transmettre_question",
              "Transmet à l'équipe de vérification de GuinéeVote une question ou une information à vérifier que les "
              "contenus publiés ne couvrent pas. Uniquement si l'usager l'accepte explicitement.",
              {"question": {"type": "string", "description": "La question ou l'affirmation, formulée seule"},
               "precision": {"type": "string", "description": "Contexte donné par l'usager (où il l'a vue, etc.)"}},
              ["question"]),
]


def formater(extraits: list[dict], depart: int) -> str:
    return "\n\n".join(f"[{depart + i}] {e['title']}\n{e['content']}" for i, e in enumerate(extraits))


class Outils:
    """État d'une question : extraits vus (dans l'ordre de leur numéro), recherches faites, actions réalisées."""

    def __init__(self, db, embedder, structure: Structure, laravel: Laravel, min_score: float, top_k: int,
                 contexte: dict | None = None, simulation: bool = False):
        self.db, self.embedder, self.structure, self.laravel = db, embedder, structure, laravel
        self.simulation = simulation  # évaluation : les actions sont notées, jamais envoyées à Laravel
        self.min_score, self.top_k = min_score, top_k
        self.contexte = contexte or {}
        self.hits: list[dict] = []
        self.recherches: list[str] = []
        self.top_score = 0.0
        self.actions: list[dict] = []

    def _ajouter(self, extraits: list[dict]) -> str:
        vus = {(h["source_id"], h["content"]) for h in self.hits}
        nouveaux = [e for e in extraits if (e["source_id"], e["content"]) not in vus]
        if not nouveaux:
            return "Aucun résultat pertinent." if not extraits else "Résultats déjà fournis plus haut."
        depart = len(self.hits) + 1
        self.hits += nouveaux
        return formater(nouveaux, depart)

    def executer(self, nom: str, arguments: str | dict) -> str:
        try:
            args = json.loads(arguments) if isinstance(arguments, str) else dict(arguments or {})
        except ValueError:
            return "Erreur : arguments illisibles."
        try:
            if nom == "chercher":
                return self.chercher(str(args.get("requete", "")))
            if nom == "statistiques_electorales":
                return self._ajouter(self.structure.statistiques(args.get("lieu")))
            if nom == "rapports_observation":
                return self._ajouter(self.structure.rapports(args.get("lieu")))
            if nom == "enregistrer_signalement":
                return self.signalement(args)
            if nom == "transmettre_question":
                return self.question(args)
        except LaravelIndisponible as e:
            return f"ÉCHEC : {e}. Dis à l'usager que l'enregistrement n'a pas pu être fait et qu'il peut réessayer."
        except Exception:
            log.exception("Outil %s en échec", nom)
            return "Erreur : outil momentanément indisponible."
        return f"Erreur : outil inconnu ({nom})."

    def chercher(self, requete: str) -> str:
        requete = redact(requete.strip()[:300])[0]
        if not requete:
            return "Erreur : requête vide."
        self.recherches.append(requete)
        hits = self.db.hybrid_search(requete, self.embedder.query(requete), k=self.top_k)
        self.top_score = max([self.top_score] + [h["similarity"] for h in hits])
        return self._ajouter([h for h in hits if h["similarity"] >= self.min_score])

    def _deja(self, type_: str) -> dict | None:
        return next((a for a in self.actions if a["type"] == type_), None)

    def signalement(self, args: dict) -> str:
        if fait := self._deja("signalement"):
            return f"Déjà enregistré : référence {fait['reference']}."
        type_ = args.get("type") if args.get("type") in TYPES_INCIDENT else "autre"
        lieu, description = str(args.get("lieu", "")).strip(), str(args.get("description", "")).strip()
        if not lieu or not description:
            return "Erreur : le lieu et la description sont nécessaires. Demande-les à l'usager."
        urgence = args.get("urgence") if args.get("urgence") in ("high", "medium", "low") else "medium"
        r = ({"id": 0, "reference": "INC-SIMULATION", "photos": 0, "statut": "simulation"} if self.simulation
             else self.laravel.signalement(type_, lieu[:255], description[:5000], urgence, self.contexte))
        self.actions.append({"type": "signalement", "id": r["id"], "reference": r["reference"]})
        photos = f", {r['photos']} photo(s) jointe(s)" if r.get("photos") else ""
        return (f"Signalement enregistré : référence {r['reference']}{photos}, statut : {r['statut']}. "
                "Donne cette référence exacte à l'usager.")

    def question(self, args: dict) -> str:
        if fait := self._deja("question"):
            return f"Déjà transmise : référence {fait['reference']}."
        question = str(args.get("question", "")).strip()
        if not question:
            return "Erreur : question vide."
        r = ({"id": 0, "reference": "Q-SIMULATION", "delai": "simulation"} if self.simulation
             else self.laravel.question(question[:2000], (str(args.get("precision") or "").strip() or None), self.contexte))
        self.actions.append({"type": "question", "id": r["id"], "reference": r["reference"]})
        return (f"Question transmise : référence {r['reference']}, réponse de l'équipe sous {r['delai']}. "
                "Donne cette référence exacte à l'usager.")
