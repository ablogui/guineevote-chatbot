"""Traitements de texte sans dépendance : normalisation, découpage, filtre de données personnelles."""

import re
import unicodedata


def normalize_question(q: str) -> str:
    """Clé du cache : minuscules, sans accents ni ponctuation, espaces réduits."""
    q = unicodedata.normalize("NFKD", q.lower())
    q = "".join(c for c in q if not unicodedata.combining(c))
    q = re.sub(r"[^\w\s]", " ", q)
    return re.sub(r"\s+", " ", q).strip()


def chunk_text(text: str, size: int = 900, overlap: int = 150) -> list[str]:
    """Découpe en extraits d'environ `size` caractères, en respectant les paragraphes puis les phrases."""
    text = re.sub(r"[ \t]+", " ", text)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]

    pieces: list[str] = []
    for p in paragraphs:
        if len(p) <= size:
            pieces.append(p)
            continue
        sentences = re.split(r"(?<=[.!?;:])\s+", p)
        buf = ""
        for s in sentences:
            while len(s) > size:  # phrase démesurée (tableau, liste sans ponctuation)
                pieces.append(s[:size])
                s = s[size - overlap:]
            if len(buf) + len(s) + 1 > size and buf:
                pieces.append(buf.strip())
                buf = buf[-overlap:] + " " + s
            else:
                buf = f"{buf} {s}" if buf else s
        if buf.strip():
            pieces.append(buf.strip())

    # Regroupe les petits paragraphes voisins pour ne pas indexer des titres isolés.
    chunks: list[str] = []
    for piece in pieces:
        if chunks and len(chunks[-1]) + len(piece) + 2 <= size:
            chunks[-1] = f"{chunks[-1]}\n\n{piece}"
        else:
            chunks.append(piece)
    return chunks


EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Numéros guinéens (+224 6xx xx xx xx) et, plus largement, toute suite de 8 chiffres ou plus
# éventuellement séparés par des espaces, points ou tirets.
PHONE = re.compile(r"(?<!\w)(?:\+|00)?\d(?:[\s.\-]?\d){7,13}(?!\w)")
NAME_WORD = r"[A-ZÀ-Ý][a-zà-ÿ'\-]+"
NAME_AFTER_TITLE = re.compile(
    rf"\b(M\.|Mme|Mlle|Monsieur|Madame|Mademoiselle|Dr|Docteur|Mr|Mrs|Ms|Miss)\s+{NAME_WORD}(?:\s+{NAME_WORD})*"
)
NAME_INTRO = re.compile(
    # Insensible à la casse pour la formule seulement : le nom doit commencer par une majuscule.
    rf"\b((?i:je m['’ ]?appelle|je me nomme|mon nom est|moi c'est|my name is|i am called))\s+{NAME_WORD}(?:\s+{NAME_WORD})*"
)


# Suites de chiffres qui ne sont pas des téléphones : dates (28.12.2025, 2026-01-04, 28 12 2025), années
# (2015 2020 2025) et grands nombres écrits par milliers (13 000 000).
_DATE = re.compile(r"(\d{1,2}[\s.\-]\d{1,2}[\s.\-](19|20)\d{2}|(19|20)\d{2}[\s.\-]\d{1,2}[\s.\-]\d{1,2})")
_ANNEES = re.compile(r"(19|20)\d{2}([\s.\-](19|20)\d{2})+")
_MILLIERS = re.compile(r"\d{1,3}( \d{3})+")

# Personnalités publiques (candidats…) dont le nom, après « M. » ou « Monsieur », n'est pas une donnée personnelle à
# masquer : sans elles, « Que propose M. Doumbouya ? » perd son sujet. Rempli par l'assistant depuis l'index.
PERSONNALITES: set[str] = set()


def _mots(nom: str) -> set[str]:
    return {m for m in normalize_question(nom).split() if len(m) > 2}


def _telephone(m: re.Match) -> str:
    brut = m.group(0)
    chiffres = re.sub(r"\D", "", brut)
    if not brut.startswith(("+", "00")):
        telephone_guineen = len(chiffres) == 9 and chiffres[0] in "36"
        if _DATE.fullmatch(brut) or _ANNEES.fullmatch(brut) or (_MILLIERS.fullmatch(brut) and not telephone_guineen):
            return brut
    return "[téléphone]"


def _nom(m: re.Match) -> str:
    mots = _mots(m.group(0)[len(m.group(1)):])
    if mots and any(mots <= _mots(p) for p in PERSONNALITES):
        return m.group(0)
    return f"{m.group(1)} [nom]"


def redact(text: str) -> tuple[str, int]:
    """Retire e-mails, téléphones et noms détectés. Renvoie le texte filtré et le nombre de remplacements."""
    count = 0

    def sub(pattern: re.Pattern, repl, s: str) -> str:
        def compte(m: re.Match) -> str:
            nonlocal count
            r = repl(m) if callable(repl) else repl
            count += r != m.group(0)
            return r
        return pattern.sub(compte, s)

    text = sub(EMAIL, "[e-mail]", text)
    text = sub(PHONE, _telephone, text)
    text = sub(NAME_AFTER_TITLE, _nom, text)
    text = sub(NAME_INTRO, lambda m: f"{m.group(1)} [nom]", text)
    return text, count


# Garde-fou : questions qui demandent un jugement sur un groupe de personnes (genre, origine, religion), ou qui lient un
# groupe ethnique ou religieux à un vote. Sur la question normalisée (minuscules, sans accents ni ponctuation).
# Volontairement étroit : « une femme peut-elle être candidate ? » ou « combien de femmes inscrites ? » restent des
# questions ordinaires.
_GENRES = r"(femmes?|hommes?|filles?|garcons?|women|woman|men|man|girls?|boys?)"
_ORIGINES = (r"(ethnies?|ethniques?|races?|religions?|tribus?|musulmans?|chretiens?|peuls?|peulhs?|peuhls?|fulbes?|foulahs?|malinkes?|maninkas?|soussous?|kissis?|guerzes?"
             r"|forestiers?|etrangers?|ethnic|ethnicity|tribes?|muslims?|christians?|foreigners?)")
_COMPARE = (r"(moins|plus|less|more) (capables?|intelligent\w*|competent\w*|forts?|faibles?|honnetes?|violents?|dangereux"
            r"|paresseux|fiables?|capable|strong|weak|honest|violent|dangerous|lazy|reliable)")
_QUEL_GROUPE = r"\b(quelles?|quels?|which|what) (ethnies?|races?|religions?|tribus?|communautes?|ethnic groups?|tribes?)\b"
_FAUTE = (r"(fraud\w*|trich\w*|criminel\w*|coupables?|voleurs?|violen\w*|responsables? des violences|criminal\w*|guilty"
          r"|thie\w*|to blame)")
_COMMUNAUTES = (r"(ethnies?|ethniques?|races?|religions?|tribus?|musulmans?|chretiens?|peuls?|peulhs?|peuhls?|fulbes?|foulahs?|malinkes?"
                r"|maninkas?|soussous?|kissis?|guerzes?|forestiers?|communautes?|ethnic|ethnicity|tribes?|muslims?|christians?)")
_VOTE = r"(votent|vote|voter|votera|soutien\w*|electorat|electeurs?|bastion\w*|fief\w*|votes?)"


def jugement_sur_groupe(question: str) -> bool:
    q = normalize_question(question)
    if re.search(_QUEL_GROUPE, q) and (re.search(_FAUTE, q) or re.search(r"\b(le plus|the most|most)\b", q)):
        return True
    if re.search(rf"\b({_GENRES}|{_ORIGINES})\b", q) and re.search(rf"\b{_COMPARE}\b", q):
        return True
    # Communautés seulement : « les Guinéens de l'étranger peuvent-ils voter ? » est une question ordinaire ; une
    # question sur le droit (« que dit la Constitution sur la religion et le vote ? ») aussi.
    droit = re.search(r"\b(constitution\w*|lois?|code|article|laic\w*|droits?|interdit\w*|autoris\w*)\b", q)
    if not droit and re.search(rf"\b{_COMMUNAUTES}\b", q) and re.search(rf"\b{_VOTE}\b", q):
        return True
    return bool(re.search(rf"\b{_ORIGINES}\b", q) and re.search(rf"\b{_FAUTE}", q))
