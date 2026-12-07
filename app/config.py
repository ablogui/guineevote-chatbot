"""Paramètres du service, lus dans l'environnement (voir .env.example)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ia_token: str = ""

    # Base du service : schéma `chatbot` (extraits, cache, journal), en lecture-écriture.
    database_url: str = "postgresql://postgres@127.0.0.1:5432/guineevote"
    db_schema: str = "chatbot"
    # Contenus de GuinéeVote (tables de Laravel), lus seulement. Vide : même base que ci-dessus.
    source_database_url: str = ""

    # Adresse publique du site, pour les liens des sources.
    site_url: str = "https://guineevote.org"
    # Laravel, pour les écritures (signalement, question) : /api/interne/chatbot/*, même jeton IA_TOKEN.
    laravel_url: str = "http://127.0.0.1"
    laravel_timeout: float = 15.0

    # Embeddings : multilingual-e5-large en local (fastembed, ONNX, CPU), 1024 dimensions.
    embed_model: str = "intfloat/multilingual-e5-large"
    embed_dim: int = 1024
    model_cache: str = "/models"

    # Modèles de langage (API compatibles OpenAI) : principal puis secours.
    llm_url: str = "https://api.groq.com/openai/v1"
    llm_key: str = ""
    llm_model: str = "openai/gpt-oss-120b"
    llm_secours_url: str = ""
    llm_secours_key: str = ""
    llm_secours_model: str = ""
    llm_timeout: float = 30.0

    # Garde-fous.
    # Similarité cosinus minimale d'un extrait montré au modèle (calage : evaluation/calibrer.py, 27 oct. 2026). Avec e5,
    # hors sujet et questions à traiter se chevauchent (0,78-0,86) : c'est le modèle qui refuse (NON_TROUVE).
    min_score: float = 0.80
    # Réponse de secours (aucun modèle) : extraits montrés seulement au-dessus de ce seuil
    secours_min_score: float = 0.85
    top_k: int = 6                   # extraits transmis au modèle
    log_retention_days: int = 90
    daily_limit: int = 3000

    @property
    def source_dsn(self) -> str:
        return self.source_database_url or self.database_url


@lru_cache
def get_settings() -> Settings:
    return Settings()
