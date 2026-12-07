"""Contenus de GuinéeVote à indexer, lus dans les tables de Laravel (lecture seule).

Une source = un contenu publié : {source_id, source_type, title, url, text}. `source_id` vaut « <type>:<id> » ; Laravel
n'a qu'à signaler qu'un contenu a changé (POST /index/<type>/<id>), le service relit la ligne et la réindexe, ou la
retire si elle n'est plus publiée.

Jamais indexés : signalements, incidents, questions des visiteurs, coordonnées des candidats.
"""

import html
import json
import re
from collections.abc import Iterator
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .text import normalize_question

OFFICIEL = Path(__file__).with_name("contexte_officiel.md")


def strip_html(s: str | None) -> str:
    """HTML de l'éditeur (TipTap, Filament) -> texte, paragraphes gardés."""
    if not s:
        return ""
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|h[1-6]|li|tr|blockquote)>", "\n\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s).replace("\xa0", " ")
    s = re.sub(r"[ \t]+", " ", s)
    return re.sub(r"\n\s*\n\s*(\n\s*)+", "\n\n", s).strip()


def json_texte(v) -> str:
    """Champs JSON (formation, expérience…) -> lignes lisibles, quelle que soit leur forme."""
    if v is None:
        return ""
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return strip_html(v)
    if isinstance(v, dict):
        return "\n".join(t for t in (json_texte(x) for x in v.values()) if t)
    if isinstance(v, list):
        return "\n".join(f"- {t}" for t in (json_texte(x) for x in v) if t)
    return str(v)


def assembler(lignes: list[tuple[str, str | None]], corps: str = "") -> str:
    """En-tête « Libellé : valeur » (valeurs vides omises), puis le corps."""
    tete = "\n".join(f"{k} : {v.strip()}" for k, v in lignes if v and str(v).strip())
    return f"{tete}\n\n{corps.strip()}".strip()


# Chaque lecteur rend les sources publiées d'un type ; avec `ident`, seulement celle-là (liste vide : à retirer).

def _faqs(c, ident=None) -> Iterator[dict]:
    for r in c.execute(
        """SELECT f.id, f.question, f.answer, fc.name AS categorie FROM faqs f
           LEFT JOIN faq_categories fc ON fc.id = f.category_id
           WHERE f.is_published AND (%(id)s::bigint IS NULL OR f.id = %(id)s)""", {"id": ident}):
        yield {"source_id": f"faq:{r['id']}", "source_type": "faq", "title": r["question"], "url": "/faq",
               "text": assembler([("Question", r["question"]), ("Catégorie", r["categorie"])],
                                 f"Réponse : {strip_html(r['answer'])}")}


def _candidats(c, ident=None) -> Iterator[dict]:
    for r in c.execute(
        """SELECT id, full_name, slug, party_name, party_acronym, profession, birth_date, short_bio, full_bio,
                  party_presentation, education, experience FROM candidates
           WHERE is_published AND (%(id)s::bigint IS NULL OR id = %(id)s)""", {"id": ident}):
        parti = r["party_name"] + (f" ({r['party_acronym']})" if r["party_acronym"] else "") if r["party_name"] else None
        corps = "\n\n".join(t for t in (
            strip_html(r["short_bio"]), strip_html(r["full_bio"]),
            f"Présentation du parti :\n{strip_html(r['party_presentation'])}" if r["party_presentation"] else "",
            f"Formation :\n{json_texte(r['education'])}" if json_texte(r["education"]) else "",
            f"Expérience :\n{json_texte(r['experience'])}" if json_texte(r["experience"]) else "",
        ) if t)
        yield {"source_id": f"candidat:{r['id']}", "source_type": "candidat", "title": r["full_name"],
               "url": f"/candidats/{r['slug']}",
               "text": assembler([("Candidat à l'élection présidentielle 2025", r["full_name"]), ("Parti", parti),
                                  ("Profession", r["profession"]),
                                  ("Date de naissance", r["birth_date"].strftime("%d/%m/%Y") if r["birth_date"] else None)],
                                 corps)}


def _propositions(c, ident=None) -> Iterator[dict]:
    props = c.execute(
        """SELECT p.id, p.title, p.description, t.name AS theme, t.slug AS theme_slug FROM proposals p
           JOIN themes t ON t.id = p.theme_id
           WHERE p.is_active AND t.is_active AND (%(id)s::bigint IS NULL OR p.id = %(id)s)""", {"id": ident}).fetchall()
    for r in props:
        positions = c.execute(
            """SELECT ca.full_name, ca.party_acronym, cp.position FROM candidate_proposals cp
               JOIN candidates ca ON ca.id = cp.candidate_id
               WHERE cp.proposal_id = %s AND ca.is_published ORDER BY ca.display_order, ca.full_name""",
            (r["id"],)).fetchall()
        corps = strip_html(r["description"])
        if positions:
            corps += "\n\nPositions des candidats :\n" + "\n".join(
                f"- {p['full_name']}" + (f" ({p['party_acronym']})" if p["party_acronym"] else "")
                + f" : {strip_html(p['position'])}" for p in positions if p["position"])
        sujet = f"« {r['title'].strip()} » (thème : {r['theme']})"
        segments = [(f"Proposition (comparateur des programmes) : {sujet}", strip_html(r["description"]))]
        segments += [(f"Position de {p['full_name']}" + (f" ({p['party_acronym']})" if p["party_acronym"] else "")
                      + f" sur {sujet} :", strip_html(p["position"])) for p in positions if p["position"]]
        yield {"source_id": f"proposition:{r['id']}", "source_type": "proposition", "title": r["title"],
               "url": f"/comparateur/theme/{r['theme_slug']}/proposition/{r['id']}",
               "text": assembler([("Proposition (comparateur des programmes)", r["title"]), ("Thème", r["theme"])],
                                 corps),
               "segments": [(e, t) for e, t in segments if t.strip()]}


def _fact_checks(c, ident=None) -> Iterator[dict]:
    for r in c.execute(
        """SELECT f.id, f.slug, f.claim, f.summary, f.analysis, f.source, f.published_at,
                  COALESCE(v.label, f.verdict) AS verdict FROM fact_checks f
           LEFT JOIN verdicts v ON v.id = f.verdict_id
           WHERE f.is_published AND (%(id)s::bigint IS NULL OR f.id = %(id)s)""", {"id": ident}):
        yield {"source_id": f"fact_check:{r['id']}", "source_type": "fact_check", "title": r["claim"][:200],
               "url": f"/desinfox/{r['slug']}",
               "text": assembler([("Vérification Desinfox (GuinéeVote)", None), ("Affirmation vérifiée", r["claim"]),
                                  ("Verdict", r["verdict"]), ("Origine de l'affirmation", r["source"]),
                                  ("Publié le", r["published_at"].strftime("%d/%m/%Y") if r["published_at"] else None),
                                  ("Résumé", strip_html(r["summary"]))],
                                 strip_html(r["analysis"]))}


def _articles(c, ident=None) -> Iterator[dict]:
    for r in c.execute(
        """SELECT id, title, slug, excerpt, content, published_at FROM articles
           WHERE status = 'published' AND (published_at IS NULL OR published_at <= now())
             AND (%(id)s::bigint IS NULL OR id = %(id)s)""", {"id": ident}):
        yield {"source_id": f"article:{r['id']}", "source_type": "article", "title": r["title"],
               "url": f"/actualites/{r['slug']}",
               "text": assembler([("Article", r["title"]),
                                  ("Publié le", r["published_at"].strftime("%d/%m/%Y") if r["published_at"] else None),
                                  ("Résumé", strip_html(r["excerpt"]))],
                                 strip_html(r["content"]))}


CATEGORIES = {"loi": "Loi", "code": "Code", "guide": "Guide", "reglement": "Règlement", "rapport": "Rapport",
              "programme": "Programme", "general": "Général"}


def _documents(c, ident=None) -> Iterator[dict]:
    for r in c.execute(
        """SELECT id, title, description, category, parsed_content FROM documents
           WHERE is_published AND coalesce(parsed_content, '') <> '' AND (%(id)s::bigint IS NULL OR id = %(id)s)""",
            {"id": ident}):
        yield {"source_id": f"document:{r['id']}", "source_type": "document", "title": r["title"],
               "url": f"/documents/{r['id']}",
               "text": assembler([("Document", r["title"]), ("Catégorie", CATEGORIES.get(r["category"], r["category"])),
                                  ("Description", strip_html(r["description"]))],
                                 r["parsed_content"])}


def _textes(c, ident=None) -> Iterator[dict]:
    """Textes saisis ou transcrits au back-office (pas de page publique)."""
    for r in c.execute(
        """SELECT id, title, description, category, content, source_reference FROM text_contents
           WHERE is_published AND coalesce(content, '') <> '' AND (%(id)s::bigint IS NULL OR id = %(id)s)""",
            {"id": ident}):
        yield {"source_id": f"texte:{r['id']}", "source_type": "texte", "title": r["title"], "url": "",
               "text": assembler([("Document", r["title"]), ("Catégorie", CATEGORIES.get(r["category"], r["category"])),
                                  ("Référence", r["source_reference"]), ("Description", strip_html(r["description"]))],
                                 strip_html(r["content"]))}


def _documents_candidats(c, ident=None) -> Iterator[dict]:
    for r in c.execute(
        """SELECT d.id, d.title, d.description, d.document_type, d.parsed_content, ca.full_name, ca.slug
           FROM candidate_documents d JOIN candidates ca ON ca.id = d.candidate_id
           WHERE d.is_public AND ca.is_published AND coalesce(d.parsed_content, '') <> ''
             AND (%(id)s::bigint IS NULL OR d.id = %(id)s)""", {"id": ident}):
        yield {"source_id": f"document_candidat:{r['id']}", "source_type": "document_candidat", "title": r["title"],
               "url": f"/candidats/{r['slug']}",
               "text": assembler([("Document du candidat", r["full_name"]), ("Titre", r["title"]),
                                  ("Type", r["document_type"]), ("Description", strip_html(r["description"]))],
                                 r["parsed_content"])}


def _actualites_electorales(c, ident=None) -> Iterator[dict]:
    for r in c.execute(
        """SELECT id, title, content, source, location, published_at FROM election_updates
           WHERE is_active AND (%(id)s::bigint IS NULL OR id = %(id)s)""", {"id": ident}):
        texte = strip_html(r["content"])
        titre = r["title"] or (texte[:90] + ("…" if len(texte) > 90 else ""))
        yield {"source_id": f"actualite_electorale:{r['id']}", "source_type": "actualite_electorale", "title": titre,
               "url": "/election-monitor",
               "text": assembler([("Actualité électorale", r["title"]),
                                  ("Date", r["published_at"].strftime("%d/%m/%Y %H:%M") if r["published_at"] else None),
                                  ("Lieu", r["location"]), ("Source", r["source"])],
                                 texte)}


def _officiel(c=None, ident=None) -> Iterator[dict]:
    """Informations électorales officielles (DGE, Cour suprême), tenues dans contexte_officiel.md : sections « ## »."""
    texte = OFFICIEL.read_text(encoding="utf-8")
    for bloc in re.split(r"(?m)^## ", texte)[1:]:
        titre, _, corps = bloc.partition("\n")
        slug = re.sub(r"[^a-z0-9]+", "-", normalize_question(titre)).strip("-")
        if ident is None or ident == slug:
            yield {"source_id": f"officiel:{slug}", "source_type": "officiel", "title": titre.strip(),
                   "url": "https://www.dge.gov.gn/", "text": f"{titre.strip()}\n\n{corps.strip()}"}


LECTEURS = {
    "officiel": _officiel,
    "faq": _faqs,
    "candidat": _candidats,
    "proposition": _propositions,
    "fact_check": _fact_checks,
    "article": _articles,
    "document": _documents,
    "texte": _textes,
    "document_candidat": _documents_candidats,
    "actualite_electorale": _actualites_electorales,
}


class Sources:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def lire(self, source_type: str, ident: int | str | None = None) -> list[dict]:
        if source_type not in LECTEURS:
            raise KeyError(source_type)
        if source_type == "officiel":
            return list(_officiel(None, ident))
        with psycopg.connect(self.dsn, row_factory=dict_row) as c:
            c.read_only = True
            return list(LECTEURS[source_type](c, int(ident) if ident is not None else None))
