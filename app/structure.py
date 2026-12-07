"""Données structurées lues à la demande dans les tables de Laravel (lecture seule) : cartographie électorale, rapports
d'observation publiés, incidents publiés. Chaque résultat prend la forme d'un extrait citable, comme ceux de la
recherche.

Rien d'autre n'est lu : ni rapports en attente, ni incidents non publiés, ni coordonnées des observateurs ou des
témoins (les incidents publiés ne montrent que leur description publique).
"""

import json

import psycopg
from psycopg.rows import dict_row

DGE = "https://www.dge.gov.gn/"
CATEGORIES_INCIDENT = {"fraud": "Fraude", "violence": "Violence", "intimidation": "Intimidation",
                       "irregularity": "Irrégularité", "material_issue": "Matériel défectueux",
                       "ballot_stuffing": "Bourrage d'urnes", "vote_buying": "Achat de votes", "other": "Autre"}
STATUTS_INCIDENT = {"pending": "en attente de vérification", "verified": "vérifié", "resolved": "résolu",
                    "rejected": "rejeté"}


def nombre(n) -> str:
    return f"{int(n or 0):,}".replace(",", " ")


def pct(v) -> str:
    return f"{float(v):.1f}".replace(".", ",") + " %" if v is not None else "non renseigné"


def bloc_stats(nom: str, r: dict) -> str:
    return (f"{nom} : {nombre(r['electeurs'])} électeurs inscrits, {nombre(r['bureaux_vote'])} bureaux de vote, "
            f"{nombre(r['centres_vote'])} centres de vote ; {pct(r['pct_hommes'])} d'hommes, "
            f"{pct(r['pct_femmes'])} de femmes.")


def extrait(source_id: str, source_type: str, titre: str, url: str, contenu: str) -> dict:
    # Similarité 1 : un résultat lu par requête exacte passe toujours le seuil de refus.
    return {"source_id": source_id, "source_type": source_type, "title": titre, "url": url, "content": contenu,
            "similarity": 1.0}


# Agrégat pondéré par le nombre d'électeurs (les pourcentages ne s'additionnent pas)
AGREGAT = """sum(electeurs) AS electeurs, sum(bureaux_vote) AS bureaux_vote, sum(centres_vote) AS centres_vote,
             sum(pct_hommes * electeurs) / nullif(sum(electeurs), 0) AS pct_hommes,
             sum(pct_femmes * electeurs) / nullif(sum(electeurs), 0) AS pct_femmes,
             max(election_year) AS annee, max(source) AS source"""
CORRESPOND = "unaccent(lower({col})) LIKE '%%' || unaccent(lower(%(lieu)s)) || '%%'"


class Structure:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def _lire(self, sql: str, params: dict | None = None) -> list[dict]:
        with psycopg.connect(self.dsn, row_factory=dict_row) as c:
            c.read_only = True
            return c.execute(sql, params or {}).fetchall()

    def statistiques(self, lieu: str | None = None) -> list[dict]:
        """Électeurs, bureaux et centres de vote : national (par région), ou pour une région, une préfecture, une
        commune."""
        lieu = (lieu or "").strip()[:80]
        if not lieu:
            regions = self._lire("SELECT region, electeurs, bureaux_vote, centres_vote, pct_hommes, pct_femmes,"
                                 " election_year AS annee, source FROM electoral_cartography WHERE level = 'region'"
                                 " ORDER BY electeurs DESC")
            if not regions:
                return []
            total = self._lire(f"SELECT {AGREGAT} FROM electoral_cartography WHERE level = 'region'")[0]
            corps = "\n".join(f"- {bloc_stats(r['region'], r)}" for r in regions)
            return [extrait("structure:cartographie:national", "statistiques",
                            f"Cartographie électorale {total['annee'] or ''} : ensemble du pays".strip(), DGE,
                            f"{bloc_stats('Total des régions', total)}\nSource : {total['source'] or 'DGE'}\n\n"
                            f"Par région :\n{corps}")]

        p = {"lieu": lieu}
        out = []
        for r in self._lire(f"SELECT region, electeurs, bureaux_vote, centres_vote, pct_hommes, pct_femmes,"
                            f" election_year AS annee, source FROM electoral_cartography"
                            f" WHERE level = 'region' AND {CORRESPOND.format(col='region')} LIMIT 2", p):
            prefs = self._lire(f"SELECT prefecture, {AGREGAT} FROM electoral_cartography WHERE level = 'commune'"
                               " AND region = %(r)s GROUP BY prefecture ORDER BY sum(electeurs) DESC",
                               {"r": r["region"]})
            corps = "\n".join(f"- {bloc_stats(x['prefecture'], x)}" for x in prefs if x["prefecture"])
            out.append(extrait(f"structure:cartographie:region:{r['region']}", "statistiques",
                               f"Cartographie électorale : région de {r['region']}", DGE,
                               f"{bloc_stats('Région de ' + r['region'], r)}\nSource : {r['source'] or 'DGE'}"
                               + (f"\n\nPar préfecture :\n{corps}" if corps else "")))
        if out:
            return out

        for x in self._lire(f"SELECT prefecture, max(region) AS region, {AGREGAT} FROM electoral_cartography"
                            f" WHERE level = 'commune' AND {CORRESPOND.format(col='prefecture')}"
                            " GROUP BY prefecture LIMIT 2", p):
            communes = self._lire("SELECT commune, electeurs, bureaux_vote, centres_vote, pct_hommes, pct_femmes"
                                  " FROM electoral_cartography WHERE level = 'commune' AND prefecture = %(p)s"
                                  " ORDER BY electeurs DESC LIMIT 40", {"p": x["prefecture"]})
            corps = "\n".join(f"- {bloc_stats(c['commune'], c)}" for c in communes if c["commune"])
            out.append(extrait(f"structure:cartographie:prefecture:{x['prefecture']}", "statistiques",
                               f"Cartographie électorale : préfecture de {x['prefecture']}", DGE,
                               f"{bloc_stats('Préfecture de ' + x['prefecture'], x)} Région : {x['region']}."
                               f"\nSource : {x['source'] or 'DGE'}\n\nPar commune :\n{corps}"))
        if out:
            return out

        for c in self._lire("SELECT commune, prefecture, region, electeurs, bureaux_vote, centres_vote, pct_hommes,"
                            f" pct_femmes, source FROM electoral_cartography WHERE level = 'commune'"
                            f" AND {CORRESPOND.format(col='commune')} ORDER BY electeurs DESC LIMIT 5", p):
            out.append(extrait(f"structure:cartographie:commune:{c['prefecture']}:{c['commune']}", "statistiques",
                               f"Cartographie électorale : commune de {c['commune']}", DGE,
                               f"{bloc_stats('Commune de ' + c['commune'], c)} Préfecture : {c['prefecture']},"
                               f" région : {c['region']}.\nSource : {c['source'] or 'DGE'}"))
        return out

    def rapports(self, lieu: str | None = None) -> list[dict]:
        """Rapports d'observation des bureaux de vote publiés, et incidents publiés, filtrés par lieu s'il est donné."""
        lieu = (lieu or "").strip()[:80]
        p = {"lieu": lieu}
        filtre_r = "" if not lieu else " AND (" + " OR ".join(
            CORRESPOND.format(col=f"coalesce({c}, '')")
            for c in ("region", "prefecture", "sous_prefecture", "localite", "centre_vote", "zone")) + ")"
        out = []

        resume = self._lire(
            "SELECT count(*) AS total, count(*) FILTER (WHERE json_array_length(coalesce(issues_detected, '[]'::json)) > 0)"
            f" AS anomalies FROM bureau_vote_reports WHERE status = 'published' AND deleted_at IS NULL{filtre_r}", p)[0]
        if resume["total"]:
            out.append(extrait(f"structure:rapports:resume:{lieu or 'national'}", "rapport",
                               "Rapports d'observation publiés" + (f" ({lieu})" if lieu else ""), "/election-monitor",
                               f"Rapports d'observation de bureaux de vote publiés{' pour ' + lieu if lieu else ''} :"
                               f" {resume['total']}, dont {resume['anomalies']} avec au moins une anomalie signalée et"
                               f" {resume['total'] - resume['anomalies']} sans anomalie."))

        for r in self._lire(
                "SELECT id, region, prefecture, sous_prefecture, localite, centre_vote, zone, bureau_vote_number,"
                " nb_electeurs_inscrits, nb_electeurs_votants, evaluation, conformity_score, issues_detected,"
                f" report_timestamp FROM bureau_vote_reports WHERE status = 'published' AND deleted_at IS NULL{filtre_r}"
                " ORDER BY report_timestamp DESC NULLS LAST LIMIT 5", p):
            lieux = ", ".join(v for v in (r["centre_vote"], r["localite"], r["zone"], r["sous_prefecture"],
                                          r["prefecture"], r["region"]) if v)
            anomalies = [a.get("label") or a.get("type") if isinstance(a, dict) else str(a)
                         for a in (json.loads(r["issues_detected"]) if isinstance(r["issues_detected"], str)
                                   else r["issues_detected"] or [])]
            lignes = [f"Lieu : {lieux or 'non précisé'}",
                      f"Bureau n° {r['bureau_vote_number']}" if r["bureau_vote_number"] else "",
                      f"Date : {r['report_timestamp']:%d/%m/%Y %H:%M}" if r["report_timestamp"] else "",
                      f"Électeurs inscrits : {nombre(r['nb_electeurs_inscrits'])}" if r["nb_electeurs_inscrits"] else "",
                      f"Votants : {nombre(r['nb_electeurs_votants'])}" if r["nb_electeurs_votants"] else "",
                      f"Évaluation : {r['evaluation']}" if r["evaluation"] else "",
                      f"Score de conformité : {r['conformity_score']}/100" if r["conformity_score"] is not None else "",
                      "Anomalies : " + "; ".join(a for a in anomalies if a) if anomalies else "Aucune anomalie signalée"]
            out.append(extrait(f"structure:rapport:{r['id']}", "rapport", f"Rapport d'observation : {lieux or r['id']}",
                               "/election-monitor", "\n".join(l for l in lignes if l)))

        filtre_i = "" if not lieu else " AND (" + " OR ".join(
            CORRESPOND.format(col=f"coalesce({c}, '')") for c in ("location", "region", "prefecture", "commune")) + ")"
        for i in self._lire(
                "SELECT id, title, category, location, region, prefecture, occurred_at, public_description, status"
                " FROM incidents WHERE is_public AND published_at IS NOT NULL AND deleted_at IS NULL"
                f" AND coalesce(public_description, '') <> ''{filtre_i} ORDER BY occurred_at DESC NULLS LAST LIMIT 5", p):
            lignes = [f"Type : {CATEGORIES_INCIDENT.get(i['category'], i['category'])}",
                      f"Lieu : {', '.join(v for v in (i['location'], i['prefecture'], i['region']) if v)}",
                      f"Date : {i['occurred_at']:%d/%m/%Y}" if i["occurred_at"] else "",
                      f"Statut : {STATUTS_INCIDENT.get(i['status'], i['status'])}", i["public_description"]]
            out.append(extrait(f"structure:incident:{i['id']}", "incident", f"Incident publié : {i['title']}",
                               "/election-monitor", "\n".join(l for l in lignes if l)))
        return out
