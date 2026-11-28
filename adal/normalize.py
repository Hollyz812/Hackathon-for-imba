"""Text normalisation (CLAUDE.md §6).

Two families of functions:
  * fold(text)      – LENGTH-PRESERVING lowercase/ё/quotes/dashes folding. Regexes run on the
                      folded text and their spans map 1:1 back to the original, so quotes in
                      evidence are always exact substrings of the input.
  * normalize/skeleton – lossy forms used only for comparing names and addresses.
"""
from __future__ import annotations

import re

QUOTES = "«»„“”‟″〝〞＂‘’‚‛`´"
DASHES = "‐‑‒–—―−－"
SPACES = "       \t\r"


def _fold_char(c: str) -> str:
    if c in "ёЁ":
        return "е"
    if c in QUOTES:
        return '"'
    if c in DASHES:
        return "-"
    if c in SPACES:
        return " "
    lc = c.lower()
    return lc if len(lc) == 1 else c


def fold(text: str) -> str:
    """Length-preserving fold: same length as input, index i maps to index i."""
    return "".join(_fold_char(c) for c in text)


def normalize(text: str) -> str:
    """lower, ё→е, unified quotes and dashes, collapsed whitespace."""
    return re.sub(r"\s+", " ", fold(text or "")).strip()


# Kazakh letters → letter class that also accepts the common "simplified" spelling
# (people often type қ as к, ү as у, і as и/i, …). Used to build regexes.
KK_CLASSES = {
    "ә": "[әа]", "ғ": "[ғг]", "қ": "[қк]", "ң": "[ңн]", "ө": "[өо]",
    "ұ": "[ұуү]", "ү": "[үуұ]", "һ": "[һх]", "і": "[іиi]",
}


def kk_re(pattern: str) -> str:
    return "".join(KK_CLASSES.get(ch, ch) for ch in pattern)


# --------------------------------------------------------------- transliteration
TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
    "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch",
    "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    # Kazakh letters → base letters (ә→а, ғ→г, қ→к, ң→н, ө→о, ұ/ү→у, һ→х, і→и)
    "ә": "a", "ғ": "g", "қ": "k", "ң": "n", "ө": "o", "ұ": "u", "ү": "u", "һ": "kh", "і": "i",
}

_LATIN_RULES = [
    ("kh", "h"), ("sch", "sh"), ("ph", "f"), ("w", "v"), ("q", "k"), ("x", "ks"),
    ("j", "zh"), ("ch", "\x01"), ("c", "k"), ("\x01", "ch"),
    ("iy", "y"), ("yy", "y"), ("yi", "y"), ("ii", "i"),
]


def translit(s: str) -> str:
    return "".join(TRANSLIT.get(c, c) for c in s)


def skeleton(s: str) -> str:
    """Script-independent comparison key: 'Ақ Желкен' == 'Ак Желкен' == 'Ak Zhelken'."""
    s = translit(normalize(s))
    for a, b in _LATIN_RULES:
        s = s.replace(a, b)
    s = re.sub(r"([a-z])\1+", r"\1", s)  # collapse doubled letters
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# Stop words for complex names (removed before comparing names).
NAME_STOP_PHRASES = [
    "жилой комплекс", "жилого комплекса", "жилом комплексе", "жилищный комплекс",
    "тұрғын үй кешені", "тұрғын үй кешенінде", "тұрғын үй кешенi", "тұрғын кешен",
    "residential complex", "жк", "ж/к", "ж.к.", "ж.к", "тұк", "түк", "ук", "мжк",
]
NAME_STOP_SKELETON = {"zhk", "tuk", "uk", "mzhk", "residence", "residential", "complex",
                      "kompleks", "zhiloy", "turgyn", "keshen", "keshen", "uy", "the"}


def strip_name_stopwords(name: str) -> str:
    s = " " + normalize(name) + " "
    for p in sorted(NAME_STOP_PHRASES, key=len, reverse=True):
        s = re.sub(r"(?<![\wәғқңөұүһі])" + re.escape(p) + r"(?![\wәғқңөұүһі])", " ", s)
    sk = [t for t in skeleton(s).split() if t not in NAME_STOP_SKELETON]
    if not sk:  # name consisted only of stop words – keep it as is
        return skeleton(name)
    return " ".join(sk)


def tokens_with_spans(text: str) -> list[tuple[str, int, int]]:
    """Word tokens of the folded text with their spans."""
    return [(m.group(0), m.start(), m.end()) for m in re.finditer(r"[\wәғқңөұүһі]+", fold(text))]


# --------------------------------------------------------------- clauses
_CLAUSE_SPLIT = re.compile(r"(?<!\d)\.(?!\d)|[!?;:\n•|]|\.(?=\s|$)")
_SENT_SPLIT = re.compile(r"(?<!\d)\.(?!\d)|[!?\n•]|\.(?=\s|$)")


def _span_around(text: str, pos: int, splitter: re.Pattern) -> tuple[int, int]:
    start = 0
    end = len(text)
    for m in splitter.finditer(text):
        if m.end() <= pos:
            start = m.end()
        elif m.start() >= pos:
            end = m.start()
            break
    # strip spaces
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def clause_span(text: str, pos: int) -> tuple[int, int]:
    """Clause = text between . ! ? ; : newline bullets."""
    return _span_around(text, pos, _CLAUSE_SPLIT)


def sentence_span(text: str, pos: int) -> tuple[int, int]:
    return _span_around(text, pos, _SENT_SPLIT)
