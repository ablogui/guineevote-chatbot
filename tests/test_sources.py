"""Mise en forme des contenus de Laravel avant indexation (sans base)."""
from app.sources import _officiel, assembler, json_texte, strip_html


def test_strip_html_garde_les_paragraphes_et_listes():
    s = strip_html("<p>Premier&nbsp;point</p><ul><li>un</li><li>deux</li></ul><p>Fin<br>ligne</p>")
    assert s == "Premier point\n\n- un\n\n- deux\n\nFin\nligne"


def test_json_texte_toutes_formes():
    assert json_texte('[{"diplome": "Master", "ecole": "UGANC"}, "Licence"]') == "- Master\nUGANC\n- Licence"
    assert json_texte(None) == "" and json_texte("[]") == ""


def test_assembler_omet_les_valeurs_vides():
    assert assembler([("Parti", "GMD"), ("Profession", None), ("Date", " ")], "Corps") == "Parti : GMD\n\nCorps"


def test_contexte_officiel_decoupe_en_sources():
    sources = list(_officiel())
    ids = [s["source_id"] for s in sources]
    assert "officiel:resultats-officiels-de-l-election-presidentielle-2025" in ids
    resultats = next(s for s in sources if "resultats" in s["source_id"])
    assert "86,72 %" in resultats["text"] and resultats["url"] == "https://www.dge.gov.gn/"
    assert list(_officiel(ident="contexte-de-l-election-presidentielle-2025"))


def test_extraits_gardent_leur_contexte():
    from app.indexer import Indexer
    long_texte = "\n\n".join(f"Mesure {i} : " + "détail " * 120 for i in range(4))
    src = {"title": "Emploi", "text": long_texte,
           "segments": [("Position de Jean Exemple (PEX) sur « Emploi » :", long_texte)]}
    morceaux = Indexer.extraits(src)
    assert len(morceaux) > 1 and all(m.startswith("Position de Jean Exemple (PEX)") for m in morceaux)
    morceaux = Indexer.extraits({"title": "Article", "text": long_texte})
    assert not morceaux[0].startswith("Article") and all(m.startswith("Article (suite)") for m in morceaux[1:])
