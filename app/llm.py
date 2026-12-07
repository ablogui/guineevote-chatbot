"""Génération par API compatibles OpenAI : fournisseur principal (GPT-OSS 120B sur Groq par défaut), puis secours
(par exemple Ollama, qui expose /v1/chat/completions)."""

import logging
import re
import time

import httpx

from .config import Settings

log = logging.getLogger("gv.llm")

# Modèles qui raisonnent avant de répondre (GPT-OSS) : le raisonnement est compté dans max_tokens. Sans marge, une
# reformulation courte (80 jetons) sort coupée.
MARGE_RAISONNEMENT = 1024


ATTENTE_MAX = 8.0  # secondes ; au-delà, on passe au secours plutôt que de faire attendre l'usager


def attente_annoncee(r: httpx.Response) -> float | None:
    """Délai d'attente annoncé par un 429 : en-tête Retry-After, sinon « try again in 1.25s » du message de Groq."""
    try:
        return float(r.headers["retry-after"])
    except (KeyError, ValueError):
        pass
    m = re.search(r"try again in ([\d.]+)(ms|s)", r.text)
    if m:
        return float(m.group(1)) / (1000 if m.group(2) == "ms" else 1)
    return None


def jetons_max(modele: str, max_tokens: int) -> int:
    """Plafond envoyé au fournisseur : max_tokens = longueur de la réponse, raisonnement en plus."""
    return max_tokens + MARGE_RAISONNEMENT if "gpt-oss" in modele.lower() else max_tokens


class NoProvider(Exception):
    """Aucun modèle utilisable : le service passe en réponse de secours. motif : « sans_cle » (rien de configuré)
    ou « echec » (tous les fournisseurs en erreur)."""

    def __init__(self, message: str, motif: str = "echec"):
        super().__init__(message)
        self.motif = motif


class LLM:
    def __init__(self, settings: Settings):
        self.s = settings
        self.on_usage = None  # rappel (nature, fournisseur, jetons envoyés, jetons reçus)

    def providers(self) -> list[dict]:
        """Fournisseurs utilisables dans l'ordre d'essai. Le secours peut se passer de clé (serveur interne)."""
        out = []
        if self.s.llm_key and self.s.llm_model:
            out.append({"nom": "principal", "url": self.s.llm_url.rstrip("/"), "cle": self.s.llm_key,
                        "modele": self.s.llm_model})
        if self.s.llm_secours_url and self.s.llm_secours_model:
            out.append({"nom": "secours", "url": self.s.llm_secours_url.rstrip("/"), "cle": self.s.llm_secours_key,
                        "modele": self.s.llm_secours_model})
        return out

    def _post(self, p: dict, corps: dict) -> httpx.Response:
        """Un appel ; sur un 429 qui annonce une attente courte (quota de jetons par minute de Groq, vite atteint
        avec les appels d'outils), on attend et on réessaie une fois avant de passer au secours."""
        for essai in range(2):
            r = httpx.post(f"{p['url']}/chat/completions", json=corps, timeout=self.s.llm_timeout,
                           headers={"Authorization": f"Bearer {p['cle']}"} if p["cle"] else {})
            attente = attente_annoncee(r) if r.status_code == 429 else None
            if essai or attente is None or attente > ATTENTE_MAX:
                return r
            log.info("Quota de %s atteint : nouvel essai dans %.1f s", p["nom"], attente)
            time.sleep(attente)
        return r

    def chat(self, messages: list[dict], max_tokens: int = 900, nature: str = "assistant") -> tuple[str, str]:
        message, provider = self.complete(messages, max_tokens=max_tokens, nature=nature)
        return message["content"], provider

    def complete(self, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 900,
                 nature: str = "assistant") -> tuple[dict, str]:
        """Message de l'assistant ({content, tool_calls}) et fournisseur. Avec `tools`, le modèle peut demander des
        appels d'outils au lieu de répondre (content vide, tool_calls rempli)."""
        fournisseurs = self.providers()
        if not fournisseurs:
            raise NoProvider("aucun modèle configuré", "sans_cle")
        errors = []
        for p in fournisseurs:
            try:
                corps = {"model": p["modele"], "messages": messages, "temperature": 0,
                         "max_tokens": jetons_max(p["modele"], max_tokens)}
                if tools:
                    corps["tools"] = tools
                r = self._post(p, corps)
                r.raise_for_status()
                data = r.json()
                choix = data["choices"][0]
                message = {"content": (choix["message"].get("content") or "").strip(),
                           "tool_calls": choix["message"].get("tool_calls") or []}
                if choix.get("finish_reason") == "length":
                    log.warning("Réponse de %s coupée à %s jetons (%s)", p["nom"], max_tokens, nature)
                if self.on_usage and (u := data.get("usage")):
                    self.on_usage(nature, f"{p['nom']}:{p['modele']}", int(u.get("prompt_tokens") or 0),
                                  int(u.get("completion_tokens") or 0))
                if message["content"] or message["tool_calls"]:
                    return message, f"{p['nom']}:{p['modele']}"
                errors.append(f"{p['nom']}: réponse vide")
            except Exception as e:  # on passe au fournisseur suivant (httpx ne cite pas la clé)
                log.warning("Fournisseur %s indisponible : %s", p["nom"], e)
                errors.append(f"{p['nom']}: {e}")
        raise NoProvider("; ".join(errors))
