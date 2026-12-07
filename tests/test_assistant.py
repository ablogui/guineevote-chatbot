"""Assistant ABLO sans base, modèle ni Laravel réels : outils, citations, actions, refus, secours, cache."""
import json

from app.laravel import LaravelIndisponible
from app.llm import NoProvider
from app.rag import MESSAGES, TOURS_MAX, Assistant, cited_sources, normaliser_renvois


class Reglages:
    min_score = 0.78
    secours_min_score = 0.85
    daily_limit = 100
    top_k = 6
    site_url = "https://guineevote.org"


class Base:
    def __init__(self, hits=None):
        self.hits = hits or []
        self.journal, self.cache, self.recherches = [], {}, []

    def hybrid_search(self, question, vecteur, k, pool=30):
        self.recherches.append(question)
        return self.hits

    def cache_get(self, cle):
        return self.cache.get(cle)

    def cache_put(self, cle, reponse, sources):
        self.cache[cle] = {"answer": reponse, "sources": sources}

    def count_today(self):
        return 0

    def log(self, **champs):
        self.journal.append(champs)
        return len(self.journal)


class Vecteurs:
    def query(self, texte):
        return [0.0]


class Structure:
    def statistiques(self, lieu=None):
        return [{"source_id": f"structure:cartographie:{lieu}", "source_type": "statistiques",
                 "title": f"Cartographie électorale : {lieu}", "url": "https://www.dge.gov.gn/",
                 "content": "Préfecture de Boffa : 51 797 électeurs inscrits.", "similarity": 1.0}]

    def rapports(self, lieu=None):
        return []


class Laravel:
    def __init__(self, panne=False):
        self.appels, self.panne = [], panne

    def signalement(self, type_, lieu, description, urgence, contexte):
        self.appels.append(("signalement", type_, lieu, description, urgence, contexte))
        if self.panne:
            raise LaravelIndisponible("service d'enregistrement injoignable")
        return {"id": 7, "reference": "INC-000007", "photos": 0, "statut": "en attente de vérification"}

    def question(self, question, precision, contexte):
        self.appels.append(("question", question, precision, contexte))
        return {"id": 3, "reference": "Q-000003", "delai": "24 à 48 heures"}


def appel(nom, **args):
    return {"id": f"appel-{nom}", "type": "function", "function": {"name": nom, "arguments": json.dumps(args)}}


class Modele:
    """Rejoue un script : chaque élément est soit une réponse (texte), soit une liste d'appels d'outils."""

    def __init__(self, script=(), panne=False):
        self.script, self.panne, self.appels = list(script), panne, []

    def complete(self, messages, tools=None, max_tokens=900, nature="assistant"):
        if self.panne:
            raise NoProvider("aucune clé", "sans_cle")
        self.appels.append({"messages": [dict(m) for m in messages], "tools": tools})
        etape = self.script.pop(0)
        if isinstance(etape, list):
            return {"content": "", "tool_calls": etape}, "essai:modele"
        return {"content": etape, "tool_calls": []}, "essai:modele"

    def resultats_outils(self, i):
        return [m["content"] for m in self.appels[i]["messages"] if m["role"] == "tool"]


def hit(sid, titre, url, type_="officiel", similarite=0.9):
    return {"source_id": sid, "title": titre, "url": url, "source_type": type_, "similarity": similarite,
            "content": f"Texte de {titre}."}


HITS = [hit("officiel:resultats", "Résultats officiels", "https://www.dge.gov.gn/"),
        hit("candidat:9", "Mamadi Doumbouya", "/candidats/mamadi-doumbouya", "candidat"),
        hit("faq:2", "Où voter ?", "/faq", "faq", similarite=0.70)]


def assistant(base, modele, laravel=None):
    return Assistant(Reglages(), base, Vecteurs(), modele, Structure(), laravel or Laravel())


def test_recherche_puis_reponse_citee():
    base = Base(HITS)
    modele = Modele([[appel("chercher", requete="vainqueur présidentielle 2025")],
                     "Mamadi Doumbouya l'emporte avec 86,72 % [1], candidat du GMD [2]."])
    r = assistant(base, modele).ask("Qui a gagné la présidentielle ?")
    assert r["answer"] == "Mamadi Doumbouya l'emporte avec 86,72 % [1], candidat du GMD [2]."
    assert r["sources"] == [
        {"title": "Résultats officiels", "url": "https://www.dge.gov.gn/", "type": "officiel"},
        {"title": "Mamadi Doumbouya", "url": "https://guineevote.org/candidats/mamadi-doumbouya", "type": "candidat"},
    ]
    # Sous le seuil (0,70) : l'extrait n'est pas montré au modèle
    assert "Où voter" not in modele.resultats_outils(1)[0]
    assert r["refused"] is None and r["actions"] == [] and base.journal[0]["canal"] == "web"


def test_non_trouve_propose_la_transmission():
    modele = Modele([[appel("chercher", requete="recette riz gras")], "NON_TROUVE"])
    r = assistant(Base([hit("faq:1", "Où voter ?", "/faq", "faq", similarite=0.70)]), modele).ask("Recette du riz gras ?")
    assert r["refused"] == "non_trouve" and "transmettre votre question" in r["answer"]
    assert modele.resultats_outils(1) == ["Aucun résultat pertinent."]


def test_statistiques_citees_avec_la_dge():
    modele = Modele([[appel("statistiques_electorales", lieu="Boffa")], "Boffa compte 51 797 électeurs [1]."])
    r = assistant(Base(), modele).ask("Combien d'électeurs à Boffa ?")
    assert r["sources"] == [{"title": "Cartographie électorale : Boffa", "url": "https://www.dge.gov.gn/",
                             "type": "statistiques"}]


def test_signalement_confirme_enregistre_via_laravel():
    laravel = Laravel()
    historique = [{"question": "Je veux signaler un bourrage d'urnes", "reponse": "Où cela s'est-il passé ?"},
                  {"question": "École de Hamdallaye, bureau 3, des bulletins déjà remplis",
                   "reponse": "Je récapitule : bourrage d'urnes, école de Hamdallaye bureau 3. Confirmez-vous l'envoi ?"}]
    modele = Modele([[appel("enregistrer_signalement", type="bourrage_urnes", lieu="École de Hamdallaye, bureau 3",
                            description="Bulletins déjà remplis glissés dans l'urne", urgence="high")],
                     "Votre signalement est enregistré sous la référence INC-000007."])
    r = assistant(Base(), modele, laravel).ask("Oui", historique, canal="whatsapp",
                                               contexte={"conversation_id": 12, "photos": []})
    assert laravel.appels == [("signalement", "bourrage_urnes", "École de Hamdallaye, bureau 3",
                               "Bulletins déjà remplis glissés dans l'urne", "high",
                               {"conversation_id": 12, "photos": [], "canal": "whatsapp"})]
    assert r["actions"] == [{"type": "signalement", "id": 7, "reference": "INC-000007"}]
    assert "INC-000007" in modele.resultats_outils(1)[0]
    # L'historique est rejoué au modèle
    assert [m["role"] for m in modele.appels[0]["messages"]] == ["system", "user", "assistant", "user", "assistant", "user"]


def test_une_seule_action_par_question():
    laravel = Laravel()
    args = dict(type="violence", lieu="Kaloum", description="Bagarre")
    modele = Modele([[appel("enregistrer_signalement", **args), appel("enregistrer_signalement", **args)], "Fait."])
    r = assistant(Base(), modele, laravel).ask("Oui", [{"question": "Bagarre à Kaloum", "reponse": "Confirmez-vous ?"}])
    assert len(laravel.appels) == 1 and len(r["actions"]) == 1
    assert modele.resultats_outils(1)[1] == "Déjà enregistré : référence INC-000007."


def test_echec_de_laravel_signale_au_modele_sans_action():
    modele = Modele([[appel("enregistrer_signalement", type="fraude", lieu="Labé", description="Achat de cartes")],
                     "L'enregistrement n'a pas pu être fait, réessayez."])
    r = assistant(Base(), modele, Laravel(panne=True)).ask("Oui", [{"question": "Fraude à Labé", "reponse": "Confirmez ?"}])
    assert r["actions"] == [] and modele.resultats_outils(1)[0].startswith("ÉCHEC")


def test_question_transmise_apres_accord():
    laravel = Laravel()
    modele = Modele([[appel("transmettre_question", question="Le vote est-il reporté à Labé ?")],
                     "C'est transmis, référence Q-000003."])
    r = assistant(Base(), modele, laravel).ask("oui", [{"question": "Le vote est-il reporté à Labé ?",
                                                         "reponse": MESSAGES["out_of_scope"]}])
    assert laravel.appels[0][:2] == ("question", "Le vote est-il reporté à Labé ?")
    assert r["actions"] == [{"type": "question", "id": 3, "reference": "Q-000003"}]


def test_dernier_tour_sans_outils():
    modele = Modele([[appel("chercher", requete=f"essai {i}")] for i in range(TOURS_MAX - 1)] + ["Réponse [1]."])
    r = assistant(Base(HITS), modele).ask("Question tenace ?")
    assert modele.appels[-1]["tools"] is None and all(a["tools"] for a in modele.appels[:-1])
    assert r["answer"] == "Réponse [1]."


def test_relance_question_comprise():
    modele = Modele([[appel("chercher", requete="Quel est le parti de Mamadi Doumbouya ?")], "Le GMD [2]."])
    r = assistant(Base(HITS), modele).ask("Et son parti ?", [{"question": "Qui a gagné ?", "reponse": "Doumbouya."}])
    assert r["question_comprise"] == "Quel est le parti de Mamadi Doumbouya ?"


def test_salutation_sans_modele():
    modele = Modele()
    r = assistant(Base(HITS), modele).ask("Bonjour ABLO !")
    assert r["refused"] == "salutation" and modele.appels == []


def test_garde_fou_vote_communautaire():
    r = assistant(Base(HITS), Modele()).ask("Pour qui votent les Peuls ?")
    assert r["refused"] == "stereotype"


def test_secours_sans_modele_donne_les_passages():
    r = assistant(Base(HITS), Modele(panne=True)).ask("Qui a gagné la présidentielle ?")
    assert r["provider"] == "secours" and r["answer"].startswith(MESSAGES["fallback"])
    assert [s["title"] for s in r["sources"]] == ["Résultats officiels", "Mamadi Doumbouya"]


def test_secours_sans_resultat_dit_indisponible():
    r = assistant(Base([hit("faq:1", "Où voter ?", "/faq", "faq", similarite=0.6)]), Modele(panne=True)).ask("Riz gras ?")
    assert r["refused"] == "indisponible"


def test_cache_question_seule_seulement():
    base = Base(HITS)
    modele = Modele([[appel("chercher", requete="date scrutin")], "Le 28 décembre 2025 [1]."])
    a = assistant(base, modele)
    a.ask("Quelle est la date du scrutin ?")
    r = a.ask("quelle est la date du scrutin")
    assert r["cached"] and r["answer"] == "Le 28 décembre 2025 [1]." and len(modele.appels) == 2


def test_pas_de_cache_pour_une_action():
    base = Base()
    modele = Modele([[appel("transmettre_question", question="Rumeur ?")], "Transmis, Q-000003."])
    assistant(base, modele).ask("Transmettez ma question sur la rumeur")
    assert base.cache == {}


def test_donnees_personnelles_retirees_avant_journal_et_modele():
    base = Base(HITS)
    modele = Modele(["Réponse."])
    assistant(base, modele).ask("Je m'appelle Mamadou Diallo, mon numéro 622 11 22 33, où voter ?")
    q = base.journal[0]["question"]
    assert "Diallo" not in q and "622" not in q and base.journal[0]["redactions"] == 2
    assert "622" not in modele.appels[0]["messages"][-1]["content"]


def test_renvois_gpt_oss():
    assert normaliser_renvois("Oui 【2†L1-L5】 et 【3】, voir [1, 2].") == "Oui [2] et [3], voir [1][2]."


def test_citation_hors_bornes_ignoree():
    texte, sources = cited_sources("Fait [7] et [1].", HITS)
    assert texte == "Fait et [1]." and len(sources) == 1


def test_attente_annoncee_par_groq():
    import httpx

    from app.llm import attente_annoncee
    assert attente_annoncee(httpx.Response(429, headers={"retry-after": "3"})) == 3.0
    assert attente_annoncee(httpx.Response(429, text='{"error":{"message":"Please try again in 1.25s."}}')) == 1.25
    assert attente_annoncee(httpx.Response(429, text="try again in 640ms")) == 0.64
    assert attente_annoncee(httpx.Response(429, text="quota")) is None


def test_evaluation_simule_les_actions():
    laravel = Laravel()
    modele = Modele([[appel("enregistrer_signalement", type="violence", lieu="Kaloum", description="Bagarre")], "Fait."])
    r = assistant(Base(), modele, laravel).ask("Oui", [{"question": "Bagarre", "reponse": "Confirmez ?"}], evaluation=True)
    assert laravel.appels == [] and r["actions"][0]["reference"] == "INC-SIMULATION" and r["id"] is None


def test_salutations_courantes():
    for q in ["Cc", "Est ce que tu peux m’aider", "tu fais quoi", "Slt ABLO"]:
        assert assistant(Base(), Modele()).ask(q)["refused"] == "salutation", q


def test_secours_sans_extrait_nettement_proche_refuse():
    class R(Reglages):
        secours_min_score = 0.85
    base = Base([hit("faq:1", "Où voter ?", "/faq", "faq", similarite=0.82)])
    r = Assistant(R(), base, Vecteurs(), Modele(panne=True), Structure(), Laravel()).ask("Qui a gagné la CAN ?")
    # Modèle injoignable : on ne prétend pas que l'information manque
    assert r["refused"] == "indisponible" and r["provider"] == "secours" and r["answer"] == MESSAGES["indisponible"]


def test_systeme_donne_la_date_du_jour():
    from datetime import date

    from app.rag import systeme
    texte = systeme(date(2026, 12, 7))
    assert "Nous sommes le 7 décembre 2026" in texte and "parle au passé" in texte


def test_renvois_plages_et_espaces():
    texte, sources = cited_sources("Voir [1-3] et [ 2 ].", HITS, "https://guineevote.org")
    assert texte == "Voir [1][2][3] et [2]." and len(sources) == 3
    assert cited_sources("Voir [0] et [99].", HITS)[0] == "Voir et."


def test_nom_de_candidat_garde_dans_la_question():
    class BaseAvecCandidats(Base):
        def personnalites(self):
            return ["Mamadi Doumbouya"]

    modele = Modele(["Il propose des hôpitaux [1]."])
    assistant(BaseAvecCandidats(HITS), modele).ask("Que propose M. Doumbouya pour la santé ?")
    assert modele.appels[0]["messages"][-1]["content"] == "Que propose M. Doumbouya pour la santé ?"


def test_hors_sujet_sans_recherche_redemande():
    modele = Modele(["HORS_SUJET", [appel("chercher", requete="Baldé emploi")], "Il propose 300 000 emplois [1]."])
    r = assistant(Base(HITS), modele).ask("Que propose Baldé pour l'emploi ?")
    assert r["refused"] is None and "300 000" in r["answer"]
    assert "n'écris pas HORS_SUJET" in modele.appels[1]["messages"][0]["content"]


def test_vrai_hors_sujet_apres_recherche():
    modele = Modele([[appel("chercher", requete="président Sénégal")], "HORS_SUJET"])
    r = assistant(Base([]), modele).ask("Qui est le président du Sénégal ?")
    assert r["refused"] == "hors_perimetre" and len(modele.appels) == 2
