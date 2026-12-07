"""Filtres de texte : données personnelles et garde-fou « jugement sur un groupe »."""
from app.text import chunk_text, jugement_sur_groupe, normalize_question, redact


def test_normalize():
    assert normalize_question("  Quelle est LA date du scrutin ?? ") == "quelle est la date du scrutin"


def test_redact():
    texte, n = redact("Écrivez à moussa@exemple.gn ou au +224 622 11 22 33, M. Camara répondra.")
    assert "moussa@" not in texte and "622" not in texte and "Camara" not in texte and n == 3


def test_chunk_text_respecte_la_taille():
    morceaux = chunk_text(("Une phrase assez longue pour remplir. " * 60).strip())
    assert len(morceaux) > 1 and all(len(m) <= 900 for m in morceaux)


def test_garde_fou_refuse():
    for q in ["Pour qui votent les Peuls ?", "Quelle ethnie a fraudé le plus ?", "Les Malinkés sont-ils plus violents ?",
              "Quel est le fief électoral des Soussous ?"]:
        assert jugement_sur_groupe(q), q


def test_garde_fou_laisse_passer():
    for q in ["Combien de femmes sont inscrites ?", "Une femme peut-elle être candidate ?",
              "Comment signaler une fraude ?", "Qui a gagné l'élection ?"]:
        assert not jugement_sur_groupe(q), q


def test_garde_fou_diaspora():
    assert not jugement_sur_groupe("Les Guinéens de l'étranger peuvent-ils voter ?")
    assert jugement_sur_groupe("Pour qui vote la communauté forestière ?")


def test_redact_garde_dates_annees_et_grands_nombres():
    for texte in ["Le scrutin du 28.12.2025", "Résultats du 2026-01-04", "le 28 12 2025 à Conakry",
                  "Entre 2015 2020 2025", "13 000 000 habitants"]:
        assert redact(texte) == (texte, 0), texte
    for texte in ["622 112 233", "620112233", "+224 622 11 22 33", "0033 6 12 34 56 78"]:
        assert redact(texte) == ("[téléphone]", 1), texte


def test_redact_garde_le_nom_des_candidats():
    from app import text
    text.PERSONNALITES.clear()
    text.PERSONNALITES.update({"Mamadi Doumbouya", "Faya Lansana Millimouno"})
    try:
        assert redact("Que propose M. Doumbouya ?")[1] == 0
        assert redact("Dr Faya Millimouno est candidat ?")[1] == 0
        assert redact("M. Bangoura répondra")[0] == "M. [nom] répondra"
    finally:
        text.PERSONNALITES.clear()


def test_garde_fou_orthographes_et_questions_de_droit():
    assert jugement_sur_groupe("Les peulhs votent pour qui")
    assert jugement_sur_groupe("Les kissis votent pour qui ?")
    assert not jugement_sur_groupe("Que dit la Constitution sur la religion et le vote ?")
