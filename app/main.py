"""API du chatbot de GuinéeVote, appelée par Laravel seulement (jeton partagé, jamais exposée au public)."""

import asyncio
import hmac
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from .config import get_settings
from .db import Database
from .embed import Embedder
from .indexer import Indexer
from .laravel import Laravel
from .llm import LLM
from .rag import Assistant
from .sources import LECTEURS, Sources
from .structure import Structure

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("gv")

settings = get_settings()
db = Database(settings.database_url, settings.embed_dim, settings.db_schema)
embedder = Embedder(settings)
llm = LLM(settings)
llm.on_usage = lambda nature, provider, tin, tout: db.usage_log(nature, provider, tin, tout)
assistant = Assistant(settings, db, embedder, llm, Structure(settings.source_dsn), Laravel(settings))
indexer = Indexer(db, embedder, Sources(settings.source_dsn))
reindexation = {"en_cours": False, "bilan": None, "erreur": None}


async def purge_loop() -> None:
    while True:
        try:
            n = await asyncio.to_thread(db.purge, settings.log_retention_days)
            if n:
                log.info("Journal : %s échange(s) de plus de %s jours supprimé(s)", n, settings.log_retention_days)
        except Exception:
            log.exception("Purge du journal impossible")
        await asyncio.sleep(24 * 3600)


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.open()
    modele = db.get_meta("embed_model")
    if modele and modele != embedder.name:
        log.warning("Modèle d'embeddings changé (%s -> %s) : index vidé, relancer la réindexation", modele, embedder.name)
        db.wipe_index()
    db.set_meta("embed_model", embedder.name)
    await asyncio.to_thread(embedder.warmup)
    tache = asyncio.create_task(purge_loop())
    yield
    tache.cancel()
    db.close()


app = FastAPI(title="GuinéeVote - chatbot", lifespan=lifespan)


def auth(authorization: str = Header(default="")) -> None:
    attendu = f"Bearer {settings.ia_token}"
    if not settings.ia_token or not hmac.compare_digest(authorization.encode(), attendu.encode()):
        raise HTTPException(401, "jeton invalide")


class Tour(BaseModel):
    question: str = Field(max_length=2000)
    reponse: str = Field(default="", max_length=6000)


class Contexte(BaseModel):
    """Repris tel quel dans les écritures demandées à Laravel ; jamais de téléphone ici."""
    conversation_id: int | None = None
    photos: list[str] = Field(default_factory=list, max_length=5)


class Ask(BaseModel):
    question: str = Field(max_length=2000)
    historique: list[Tour] = Field(default_factory=list, max_length=6)
    canal: str = Field(default="web", pattern=r"^(web|whatsapp|test)$")
    contexte: Contexte = Field(default_factory=Contexte)
    evaluation: bool = False  # jeu d'évaluation rejoué : ni cache, ni journal, ni limite quotidienne


class Feedback(BaseModel):
    exchange_id: int
    value: int = Field(ge=-1, le=1)


def type_connu(source_type: str) -> None:
    if source_type not in LECTEURS:
        raise HTTPException(404, f"type inconnu : {source_type} (types : {', '.join(LECTEURS)})")


@app.get("/health")
def health() -> dict:
    return {"ok": True, "embed_model": embedder.name, "llm": [f"{p['nom']}:{p['modele']}" for p in llm.providers()],
            "reindexation_en_cours": reindexation["en_cours"]}


@app.post("/ask", dependencies=[Depends(auth)])
def ask(body: Ask) -> dict:
    return assistant.ask(body.question, [t.model_dump() for t in body.historique], canal=body.canal,
                         contexte=body.contexte.model_dump(), evaluation=body.evaluation)


@app.post("/index/{source_type}/{ident}", dependencies=[Depends(auth)])
def index_un(source_type: str, ident: str) -> dict:
    """Laravel signale qu'un contenu a été créé, modifié ou supprimé : relu, puis réindexé ou retiré."""
    type_connu(source_type)
    return indexer.un(source_type, ident)


@app.delete("/index/{source_type}/{ident}", dependencies=[Depends(auth)])
def index_retirer(source_type: str, ident: str) -> dict:
    type_connu(source_type)
    return {"retire": db.delete_source(f"{source_type}:{ident}") > 0}


@app.post("/reindex", dependencies=[Depends(auth)], status_code=202)
def reindex(types: list[str] | None = None) -> dict:
    """Réindexation complète en arrière-plan (plusieurs minutes avec de gros documents)."""
    for t in types or []:
        type_connu(t)
    if reindexation["en_cours"]:
        raise HTTPException(409, "réindexation déjà en cours")
    reindexation.update(en_cours=True, erreur=None)

    def tourner():
        try:
            reindexation["bilan"] = indexer.tout(types)
        except Exception as e:
            log.exception("Réindexation interrompue")
            reindexation["erreur"] = str(e)
        finally:
            reindexation["en_cours"] = False

    threading.Thread(target=tourner, daemon=True).start()
    return {"lancee": True}


@app.get("/reindex", dependencies=[Depends(auth)])
def reindex_etat() -> dict:
    return reindexation


@app.post("/feedback", dependencies=[Depends(auth)])
def feedback(body: Feedback) -> dict:
    return {"ok": db.feedback(body.exchange_id, body.value)}


@app.get("/stats", dependencies=[Depends(auth)])
def stats() -> dict:
    return db.stats()
