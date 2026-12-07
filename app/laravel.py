"""Écritures déléguées à Laravel (routes /api/interne/chatbot/*) : le service ne touche jamais aux tables métier."""

import logging

import httpx

from .config import Settings

log = logging.getLogger("gv.laravel")


class LaravelIndisponible(Exception):
    """L'enregistrement n'a pas pu être fait : le modèle doit le dire à l'usager, sans inventer de référence."""


class Laravel:
    def __init__(self, settings: Settings):
        self.s = settings

    def _post(self, chemin: str, donnees: dict) -> dict:
        try:
            r = httpx.post(f"{self.s.laravel_url.rstrip('/')}/api/interne/chatbot/{chemin}", json=donnees,
                           headers={"Authorization": f"Bearer {self.s.ia_token}", "Accept": "application/json"},
                           timeout=self.s.laravel_timeout)
        except httpx.HTTPError as e:
            log.warning("Laravel injoignable (%s) : %s", chemin, e)
            raise LaravelIndisponible("service d'enregistrement injoignable") from e
        if r.status_code == 429:
            raise LaravelIndisponible("trop de demandes pour cette conversation, réessayer plus tard")
        if r.status_code == 422:
            raise LaravelIndisponible(f"données refusées : {r.json().get('message', '')}")
        if r.status_code >= 400:
            log.warning("Laravel a refusé %s : %s %s", chemin, r.status_code, r.text[:300])
            raise LaravelIndisponible(f"enregistrement refusé ({r.status_code})")
        return r.json()

    def signalement(self, type_: str, lieu: str, description: str, urgence: str, contexte: dict) -> dict:
        return self._post("signalements", {"type": type_, "lieu": lieu, "description": description,
                                           "urgence": urgence, "contexte": contexte})

    def question(self, question: str, precision: str | None, contexte: dict) -> dict:
        return self._post("questions", {"question": question, "precision": precision, "contexte": contexte})
