# Chatbot GuinéeVote — service de réponses sourcées

Service Python (FastAPI) qui répond aux questions des citoyens sur l'élection présidentielle guinéenne de 2025, sur le
web et sur WhatsApp, **uniquement à partir de contenus vérifiés et en citant ses sources**.

Il fait partie du projet **PACTE — Participation Active et Citoyenne des jeunes pour une Transition Électorale
inclusive**, porté par l'Association des Blogueurs de Guinée (ABLOGUI) avec le soutien de l'Election Civic Tech Fund
d'AfricTivistes. En service sur https://guineevote.ablogui.org.

La méthode de conception (choix, garde-fous, évaluation) est décrite dans le dépôt
[`pacte-guinee`](https://github.com/ablogui/pacte-guinee) ; ce dépôt-ci en contient le code.

## Ce que fait le service

- **Recherche hybride** dans les contenus publiés de la plateforme (FAQ, candidats et programmes, fact-checks,
  articles, textes officiels, actualités électorales) : vecteurs `pgvector` (HNSW, cosinus) + recherche plein texte
  PostgreSQL en français sans accents, fusionnées par RRF.
- **Embeddings locaux** : `intfloat/multilingual-e5-large` (fastembed, 1024 dimensions), sans envoyer les contenus
  à un tiers pour l'indexation.
- **Réponse à partir des extraits seulement**, citations numérotées `[n]`, température 0, refus sous un seuil de
  similarité (`MIN_SCORE`).
- **Outils appelés par le modèle** : rechercher, consulter les statistiques électorales et les rapports
  d'observation publiés, enregistrer un signalement d'incident ou transmettre une question à l'équipe (dans les deux
  cas après récapitulatif et accord explicite de l'usager).
- **Garde-fous** : filtrage des données personnelles avant tout envoi au modèle et dans le journal, refus des
  questions qui associent un vote ou une fraude à une communauté, neutralité entre candidats, limite quotidienne,
  journal purgé après 90 jours.
- **Modèle de langage interchangeable** : toute API compatible OpenAI (Groq, Ollama local, etc.), avec un secours
  facultatif ; sans modèle disponible, le service renvoie les passages trouvés plutôt que d'inventer.

## Architecture

```
Usager (web / WhatsApp Cloud API)
        │
        ▼
Plateforme web (Laravel) ── conversations, numéros, photos, back-office, statistiques
        │  POST /ask                       ▲  POST /api/interne/chatbot/{signalements,questions}
        ▼                                  │
Service chatbot (ce dépôt, FastAPI) ───────┘
        │
        ▼
PostgreSQL : tables de contenus (lecture seule) + schéma `chatbot` (extraits, cache, journal)
```

Le service **ne connaît jamais le numéro de téléphone** de l'usager : il ne reçoit qu'un identifiant de conversation,
et c'est la plateforme qui rattache un signalement à son auteur.

Le service lit les tables de contenus de la plateforme d'origine (`app/sources.py`). Pour le réutiliser dans un autre
contexte, il suffit d'adapter ce fichier à vos propres tables, ainsi que `app/contexte_officiel.md` (faits officiels
indexés comme sources citables).

## Démarrer

```bash
uv venv -p 3.12 && uv pip install -e ".[dev,local]"
cp .env.example .env          # IA_TOKEN, DATABASE_URL, LLM_URL, LLM_KEY, LLM_MODEL…
.venv/bin/pytest
.venv/bin/python -m app.reindex
.venv/bin/uvicorn app.main:app --port 8000
```

Prérequis : PostgreSQL avec les extensions `vector` et `unaccent`. Le modèle d'embeddings (~2,2 Go) est téléchargé au
premier usage dans `MODEL_CACHE`.

Avec Docker : `docker build -t chatbot .` puis `docker run --env-file .env -v modeles:/models -p 8000:8000 chatbot`.

En production, utiliser un rôle PostgreSQL dédié qui n'écrit que dans son schéma et ne lit que les colonnes
nécessaires : voir `deploy/role-chatbot.sql`.

## API

Jeton `IA_TOKEN` en `Authorization: Bearer` (sauf `/health`).

| Route | Rôle |
| --- | --- |
| `GET /health` | État du service et des modèles |
| `POST /ask` | `{question, historique, canal: web\|whatsapp\|test, contexte}` → `{answer, sources, refused, actions, …}` |
| `POST /index/{type}/{id}` / `DELETE /index/{type}/{id}` | Réindexer ou retirer un contenu modifié |
| `POST /reindex` / `GET /reindex` | Réindexation complète / son état |
| `POST /feedback` | Avis de l'usager sur une réponse (`-1`, `0`, `1`) |
| `GET /stats` | Volume de l'index et des échanges |

Motifs de refus (`refused`) : `vide`, `salutation`, `stereotype`, `limite_quotidienne`, `hors_perimetre`,
`non_trouve`, `indisponible`.

## Évaluation

`evaluation/` contient le jeu de questions de test (dont des questions posées telles quelles par de vrais usagers,
anonymes) avec le comportement attendu, l'outil de notation (`noter.py`) et le calibrage du seuil de pertinence
(`calibrer.py`). Les réponses rejouées se placent dans `evaluation/resultats/` ; `noter.py` en tire
`evaluation/rapport.md`. Ces fichiers ne sont pas versionnés.

## Licence

Code sous licence [GNU AGPL-3.0](LICENSE) : vous pouvez l'utiliser, le modifier et le redistribuer ; si vous le
proposez en service en ligne, vous devez publier vos modifications sous la même licence.

© 2025-2026 Association des Blogueurs de Guinée (ABLOGUI).
