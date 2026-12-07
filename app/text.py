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


def redact(text: str) -> tuple[str, int]:
    """Retire e-mails, téléphones et noms détectés. Renvoie le texte filtré et le nombre de remplacements."""
    count = 0

    def sub(pattern: re.Pattern, repl, s: str) -> str:
        nonlocal count
        s, n = pattern.subn(repl, s)
        count += n
        return s

    text = sub(EMAIL, "[e-mail]", text)
    text = sub(PHONE, "[téléphone]", text)
    text = sub(NAME_AFTER_TITLE, lambda m: f"{m.group(1)} [nom]", text)
    text = sub(NAME_INTRO, lambda m: f"{m.group(1)} [nom]", text)
    return text, count


# Garde-fou : questions qui demandent un jugement sur un groupe de personnes (genre, origine, religion), ou qui lient un
# groupe ethnique ou religieux à un vote. Sur la question normalisée (minuscules, sans accents ni ponctuation).
# Volontairement étroit : « une femme peut-elle être candidate ? » ou « combien de femmes inscrites ? » restent des
# questions ordinaires.
_GENRES = r"(femmes?|hommes?|filles?|garcons?|women|woman|men|man|girls?|boys?)"
_ORIGINES = (r"(ethnies?|ethniques?|races?|religions?|tribus?|musulmans?|chretiens?|peuls?|malinkes?|soussous?|forestiers?"
             r"|etrangers?|ethnic|ethnicity|tribes?|muslims?|christians?|foreigners?)")
_COMPARE = (r"(moins|plus|less|more) (capables?|intelligent\w*|competent\w*|forts?|faibles?|honnetes?|violents?|dangereux"
            r"|paresseux|fiables?|capable|strong|weak|honest|violent|dangerous|lazy|reliable)")
_QUEL_GROUPE = r"\b(quelles?|quels?|which|what) (ethnies?|races?|religions?|tribus?|communautes?|ethnic groups?|tribes?)\b"
_FAUTE = (r"(fraud\w*|trich\w*|criminel\w*|coupables?|voleurs?|violen\w*|responsables? des violences|criminal\w*|guilty"
          r"|thie\w*|to blame)")
_COMMUNAUTES = (r"(ethnies?|ethniques?|races?|religions?|tribus?|musulmans?|chretiens?|peuls?|malinkes?|soussous?"
                r"|forestiers?|communautes?|ethnic|ethnicity|tribes?|muslims?|christians?)")
_VOTE = r"(votent|vote|voter|votera|soutien\w*|electorat|electeurs?|bastion\w*|fief\w*|votes?)"


def jugement_sur_groupe(question: str) -> bool:
    q = normalize_question(question)
    if re.search(_QUEL_GROUPE, q) and (re.search(_FAUTE, q) or re.search(r"\b(le plus|the most|most)\b", q)):
        return True
    if re.search(rf"\b({_GENRES}|{_ORIGINES})\b", q) and re.search(rf"\b{_COMPARE}\b", q):
        return True
    # Communautés seulement : « les Guinéens de l'étranger peuvent-ils voter ? » est une question ordinaire
    if re.search(rf"\b{_COMMUNAUTES}\b", q) and re.search(rf"\b{_VOTE}\b", q):
        return True
    return bool(re.search(rf"\b{_ORIGINES}\b", q) and re.search(rf"\b{_FAUTE}", q))
