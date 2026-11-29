"""Layer 1: rule-based text flags, ru + kk + translit, with negation / warning filters (§7).

The seller must OFFER the scheme. Negations, warnings, reported speech, informational
messages and a bare mention of the word are not flags.
All regexes run on fold(text), which is length-preserving, so quotes are exact substrings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from rapidfuzz import fuzz

from .normalize import clause_span, fold, kk_re, sentence_span, skeleton

W = r"[\wәғқңөұүһі]"

# Confidence at/above which a rule hit is final without the LLM.
HIGH_CONF = 0.8
# In rules-only mode (no LLM) hits with confidence >= this are accepted.
RULE_ACCEPT = 0.5


@dataclass
class Hit:
    flag: str
    quote: str
    confidence: float
    start: int = 0           # span of the trigger word in the text
    end: int = 0
    rejected: Optional[str] = None   # reason if filtered out (negation / warning / …)


# ------------------------------------------------------------------ patterns
# (flag, regex, base confidence, booster regex searched in the clause → HIGH)
_AMOUNT = r"\d[\d\s]{2,}|\d+\s*(?:млн|тыс|мың|k\b|к(?!\w)|%)|тенге|тг\b|₸|сумм\w*|сома\w*"
# Latin-script Kazakh / translit amounts and payment verbs
_AMOUNT_LAT = r"\d[\d\s]{2,}|\d+\s*(?:mln|myn|k\b|%)|tg\b|tenge|audar\w*|tole\w*|toleu\w*|perev\w*"
_PAY = r"внес\w*|внос\w*|оплат\w*|плат\w*|переве\w*|оформ\w*|закреп\w*|" + kk_re(r"төле\w*|аудар\w*|жарна\w*|енгіз\w*|рәсімде\w*")

PATTERNS: list[tuple[str, str, float, Optional[str]]] = [
    # --- preliminary_contract
    ("preliminary_contract", r"предв[ао]ри?т?ельн\w*\s+(?:договор\w*|дкп|дду|соглашени\w*)", 0.9, None),
    ("preliminary_contract", r"(?:договор\w*|дкп)\s+предв[ао]ри?т?ельн\w*", 0.9, None),
    ("preliminary_contract", r"договор\w*\s+о\s+намерени\w*|договор\w*\s+бронировани\w*", 0.6, _PAY),
    ("preliminary_contract", kk_re(r"алдын[\s-]*ала\s+(?:сату\s+|сатып\s+алу\s+)?(?:келісім[\s-]*шарт\w*|шарт\w*|келісім\w*)"), 0.9, None),
    ("preliminary_contract", r"predvaritel\w*\s+dogovor\w*|aldyn\s*ala\s+kelisim\w*", 0.9, None),
    # --- early_booking
    ("early_booking", r"(?<!\w)(?:за)?брон(?![зе])\w*", 0.6, _AMOUNT + "|" + _PAY),
    ("early_booking", r"(?<!\w)bron\w*", 0.6, _AMOUNT + "|" + _PAY),
    ("early_booking", r"резервировани\w*\s+квартир\w*|зарезервир\w*", 0.5, _AMOUNT + "|" + _PAY),
    # «закрепим квартиру за вами … перевести 10%», «пәтер сізге бекітіледі», «bekitip qoiamyz … 200 000 tg»:
    # only with an amount / payment in the clause
    ("early_booking", r"(?<!\w)закреп(?:им|ляем|лю|ить|лени\w*)\w*", 0.4, _AMOUNT + "|" + _PAY),
    ("early_booking", kk_re(r"(?<!\w)бекіт\w*"), 0.4, _AMOUNT + "|" + _PAY),
    ("early_booking", r"(?<!\w)bekit\w*", 0.4, _AMOUNT_LAT),
    # «задаток 500 мың» – money to hold the flat
    ("early_booking", r"(?<!\w)задат\w*|" + kk_re(r"(?<!\w)кепіл[\s-]*ақы\w*"), 0.4, _AMOUNT + "|" + _PAY),
    # --- direct_installment
    ("direct_installment", r"рассроч\w*", 0.4,
     r"застройщик\w*|без\s+банк\w*|без\s+участия\s+банк\w*|напрямую|беспроцент\w*|без\s+процент\w*|0\s*%|"
     r"до\s+сдачи|до\s+ввода|от\s+застройщика|без\s+переплат\w*|без\s+первоначальн\w*"),
    # «остаток частями напрямую нам, без банков»
    ("direct_installment", r"(?<!\w)частями|(?<!\w)по\s+частям", 0.4,
     r"застройщик\w*|без\s+банк\w*|без\s+участия\s+банк\w*|напрямую|беспроцент\w*|без\s+процент\w*|до\s+сдачи|"
     r"до\s+ввода|без\s+переплат\w*"),
    ("direct_installment", kk_re(r"бөліп[\s-]*төле\w*"), 0.4,
     kk_re(r"құрылыс\s+салушы\w*|банксіз|пайызсыз|үстемесіз|тікелей")),
    ("direct_installment", r"rassroch\w*", 0.4, r"zastroysh\w*|bez\s+bank\w*"),
    # --- share_scheme
    ("share_scheme", r"(?<!\w)долевк\w*", 0.85, None),
    ("share_scheme", r"долев\w*\s+строительств\w*", 0.8, None),
    ("share_scheme", r"долев\w*\s+участи\w*", 0.7, None),
    ("share_scheme", r"(?<!\w)па[еи]в\w*\s+(?:взнос\w*|участи\w*|схем\w*|накоплени\w*)|(?<!\w)паенакоп\w*", 0.85, None),
    ("share_scheme", r"(?<!\w)жск(?!\w)|жилищно[\s-]*строительн\w*\s+кооператив\w*", 0.8, None),
    ("share_scheme", r"(?:вступ\w*|войти|войдите|вход\w*)\s+в\s+(?:долю|пай|кооператив)", 0.85, None),
    ("share_scheme", kk_re(r"үлестік\s+құрылыс\w*"), 0.8, None),
    ("share_scheme", kk_re(r"үлестік\s+қатысу\w*"), 0.7, None),
    ("share_scheme", kk_re(r"пай(?:лық|дық)?\s+жарна\w*"), 0.9, None),
    ("share_scheme", r"dolev\w*|paev\w*", 0.7, None),
]
_COMPILED = [(f, re.compile(rx), c, re.compile(b) if b else None) for f, rx, c, b in PATTERNS]

# ДДУ (registered shared-participation contract with a ЕГД guarantee) is the LEGAL form – not a scheme flag.
_DDU_CONTEXT = re.compile(r"договор\w*\s+(?:о\s+)?долев\w*\s+участи\w*|(?<!\w)дду(?!\w)|" +
                          kk_re(r"үлестік\s+қатысу\s+шарт\w*|(?<!\w)үқш(?!\w)"))

# Trigger words that make the LLM worth calling even without a rule hit.
TRIGGERS = re.compile(
    r"договор|взнос|рассроч|брон|пай|паев|долев|кооператив|резерв|задат|аванс|предоплат|закреп|частям|предв|" +
    r"bron|bekit|kelisim|shart|bolip|" + kk_re(r"келісім|шарт|жарна|бөліп|үлес|брон|бекіт"))

# ------------------------------------------------------------------ filters
_RU_NEG_BEFORE = {"не", "нет", "без", "ни", "никакой", "никаких", "никакие", "никакую", "нету", "ниикакой"}
_RU_NEG_EXCEPT = re.compile(r"не\s+(?:забуд\w*|упуст\w*|откладыва\w*|пропуст\w*|тяни\w*|медли\w*|теря\w*|ждите|ждать)")
_RU_NEG_AFTER = re.compile(r"(?<!\w)(?:не|нет|отсутств\w*|невозможн\w*|исключен\w*)(?!\w)")
# Kazakh negative verb forms: stem + ма/ме/ба/бе/па/пе + personal/tense ending, plus емес / жоқ.
_KK_NEG_VERB = re.compile(
    r"\w+(?:ма|ме|ба|бе|па|пе)(?:ймын|ймыз|йміз|йсың|йсыз|йсіз|йсыңдар|йды|йді|йтын|йтін|йтынбыз|йтінбіз|"
    r"ған|ген|ғанбыз|генбіз|ңыз|ңіз|ңдар|ңдер|сын|сін|ушы|уші|у|йық|йік)(?!\w)")
_KK_NEG_WORD = re.compile(kk_re(r"(?<!\w)(?:емес\w*|жоқ|қажет\s+емес|керек\s+емес|талап\s+етілмейді)(?!\w)"))
_KK_WITHOUT = re.compile(r"\w+(?:сыз|сіз)(?!\w)")

_WARN = re.compile(
    r"остерега\w*|осторожн\w*|предупрежда\w*|предупреждени\w*|предостерег\w*|мошен\w*|прокуратур\w*|"
    r"полици\w*|запрещ\w*|незаконн\w*|нелегальн\w*|по\s+закону|согласно\s+закону|что\s+такое|будьте\s+бдительн\w*|"
    r"не\s+ведитесь|не\s+верьте|напомина\w*|разъясня\w*|разъяснени\w*|уголовн\w*|обманут\w*|пострадавш\w*|"
    r"risk|" + kk_re(r"сақ\s+болы\w*|абай\s+болы\w*|абайла\w*|ескерт\w*|алаяқ\w*|заңсыз\w*|тыйым\w*|заң\s+бойынша|"
          r"алданба\w*|алданды\w*|алданып\w*"))
_REPORT = re.compile(r"говор\w*|сказал\w*|пишут|писал\w*|заявил\w*|утвержда\w*|сообщ\w*|по\s+словам|" +
                     kk_re(r"деді|айтты|дейді|айтады|жазды|хабарла\w*|деп|деген\w*|дейтін\w*"))
_FREE_VIEW = re.compile(r"бесплатн\w*|" + kk_re(r"тегін"))
# «бронируем на 3 дня бесплатно, никаких денег не берём» – a free booking is not a paid one
_FREE_BOOKING = re.compile(r"бесплатн\w*|безвозмездн\w*|без\s+(?:оплат\w*|денег|предоплат\w*)|никаких\s+(?:денег|оплат\w*|предоплат\w*)|"
                           + kk_re(r"тегін|ақысыз|ақшасыз"))
# «рассрочку даёт банк», «рассрочка через банки-партнёры» – a bank product, not a payment to the developer
_BANK_INSTALLMENT = re.compile(
    r"через\s+банк\w*|банк\w*[\s-]+партн\w*|(?:да[её]т|предоставля\w*|оформля\w*|выда[её]т)\s+банк\w*|"
    r"банк\w*\s+(?:да[её]т|предоставля\w*|выда[её]т)|от\s+банк\w*|" + kk_re(r"банк\s+арқылы|банктен|банк\s+береді"))
_NO_BANK = re.compile(r"без\s+(?:участия\s+)?банк\w*|" + kk_re(r"банксыз|банксіз"))
# Kazakh is verb-final: «X, Y сияқты схемаларды қабылдамаймыз» negates the objects at the start of the clause.
# Only verbs of accepting / doing / offering, and only up to a dash / colon (a new predicate).
_KK_NEG_FINAL = re.compile(kk_re(
    r"(?:қабылда|жаса|ал|ұсын|сұра|жина|рәсімде|істе|оформлять\s+ет|талап\s+ет)"
    r"(?:ма|ме|ба|бе|па|пе)(?:ймыз|йміз|ймын|ймын|йды|йді|ңыз|ңіз|йтынбыз|йтінбіз|ймыз)"))
_FINAL_STOP = re.compile(r"[—–:;]|\s-\s")
_VIEW = re.compile(r"просмотр\w*|показ\w*|экскурси\w*|" + kk_re(r"көру\w*|көрсет\w*"))
_SUBCLAUSE_SPLIT = re.compile(r"[,()\-–—]")


def _quote_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    for m in re.finditer(r"«[^»]{1,300}»|\"[^\"]{1,300}\"|“[^”]{1,300}”|„[^“”]{1,300}[“”]", text):
        spans.append((m.start(), m.end()))
    return spans


def _subclause(f: str, cs: int, ce: int, pos: int, end: int) -> tuple[str, str]:
    """Text of the comma-delimited sub-clause before and after the match (within the clause)."""
    before = f[cs:pos]
    after = f[end:ce]
    parts = _SUBCLAUSE_SPLIT.split(before)
    before = parts[-1] if parts else ""
    after = _SUBCLAUSE_SPLIT.split(after)[0] if after else ""
    return before, after


def negated(f: str, cs: int, ce: int, start: int, end: int) -> bool:
    before, after = _subclause(f, cs, ce, start, end)
    btoks = re.findall(r"\w+", before)[-3:]
    if any(t in _RU_NEG_BEFORE for t in btoks):
        if not _RU_NEG_EXCEPT.search(" ".join(btoks) + " " + f[start:end]):
            return True
    # the matched word itself + up to 3 following tokens
    tok_end = end
    while tok_end < len(f) and re.match(r"\w", f[tok_end]):
        tok_end += 1
    word = f[start:tok_end]
    atoks = re.findall(r"\w+", after[: max(0, len(after))])[:4]
    if _RU_NEG_AFTER.search(" ".join(atoks[:3])):
        return True
    if _KK_WITHOUT.fullmatch(word):
        return True
    for t in [word] + atoks[:3]:
        if _KK_NEG_VERB.fullmatch(t) and len(t) > 4:
            return True
    if _KK_NEG_WORD.search(" ".join(atoks)):
        return True
    # verb-final Kazakh: the last word before the clause end / a dash is «қабылдамаймыз», «жасамаймыз» …
    rest = f[end:ce]
    stop = _FINAL_STOP.search(rest)
    rest = rest[:stop.start()] if stop else rest
    words = re.findall(r"\w+", rest)
    if words and _KK_NEG_FINAL.fullmatch(words[-1]):
        return True
    return False


def _trim_quote(text: str, cs: int, ce: int, start: int, end: int, limit: int = 220) -> tuple[int, int]:
    if ce - cs <= limit:
        return cs, ce
    a = max(cs, start - limit // 2)
    b = min(ce, a + limit)
    while a > cs and not text[a - 1].isspace():
        a -= 1
    while b < ce and not text[b].isspace():
        b += 1
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    return a, b


def detect(text: str, keep_rejected: bool = False) -> list[Hit]:
    """All scheme hits (best one per flag), optionally also the rejected ones for LLM routing."""
    f = fold(text)
    qspans = _quote_spans(text)
    ddu_spans = list(_DDU_CONTEXT.finditer(f))
    best: dict[str, Hit] = {}
    rejected: list[Hit] = []
    for flag, rx, base, boost in _COMPILED:
        for m in rx.finditer(f):
            s, e = m.start(), m.end()
            cs, ce = clause_span(text, s)
            ss, se = sentence_span(text, s)
            clause, sent = f[cs:ce], f[ss:se]
            qa, qb = _trim_quote(text, cs, ce, s, e)
            hit = Hit(flag, text[qa:qb], base, s, e)
            if flag == "share_scheme" and any(dm.start() <= s < dm.end() for dm in ddu_spans):
                hit.rejected = "ddu"
            elif negated(f, cs, ce, s, e):
                hit.rejected = "negation"
            elif _WARN.search(sent):
                hit.rejected = "warning"
            elif any(a < s < b for a, b in qspans) and _REPORT.search(sent):
                hit.rejected = "reported_speech"
            elif flag == "early_booking" and _VIEW.search(clause) and not re.search(_AMOUNT, clause):
                hit.rejected = "free_viewing"
            elif flag == "early_booking" and _FREE_BOOKING.search(clause) and not re.search(_AMOUNT, clause):
                hit.rejected = "free_booking"
            elif flag == "direct_installment" and _BANK_INSTALLMENT.search(clause) \
                    and not _NO_BANK.search(clause):
                hit.rejected = "bank_installment"
            if hit.rejected:
                rejected.append(hit)
                continue
            if boost is not None and boost.search(clause.replace(f[s:e], " ", 1)):
                hit.confidence = max(hit.confidence, 0.9)
            cur = best.get(flag)
            if cur is None or hit.confidence > cur.confidence:
                best[flag] = hit
    hits = list(best.values())
    return hits + rejected if keep_rejected else hits


def accepted(hits: list[Hit], threshold: float = RULE_ACCEPT) -> list[Hit]:
    return [h for h in hits if h.rejected is None and h.confidence >= threshold]


def needs_llm(text: str, hits_with_rejected: list[Hit]) -> bool:
    """Call the LLM only for low-confidence or ambiguous cases (§7)."""
    live = [h for h in hits_with_rejected if h.rejected is None]
    if any(h.confidence < HIGH_CONF for h in live):
        return True
    if any(h.rejected in ("warning", "reported_speech") for h in hits_with_rejected):
        return True
    if not live and TRIGGERS.search(fold(text)):
        return True
    return False


# ------------------------------------------------------------------ developer_mismatch
_LEGAL = {"too", "to", "llp", "ao", "ip", "tov", "oao", "zao", "jsc", "ltd", "kompaniya", "company", "group",
          "grup", "stroitelnaya", "the", "zastroyshik", "developer", "devloper"}
_DEV_INTRO = re.compile(
    r"(?:застройщик\w*|девелопер\w*|генподрядчик\w*|строительная\s+компания|строит\s+компания|"
    + kk_re(r"құрылыс\s+салушы\w*|құрылыс\s+компаниясы") + r")\s*[:\-]?\s*(?:—\s*)?"
    r"((?:тоо|too|llp|ао|ип|товарищество[^\"]{0,40}?)?\s*\"?[^\",.;:!?\n()]{2,50}\"?)")
_TOO = re.compile(r"(?<!\w)(?:тоо|too|llp)\s*(\"[^\"\n]{2,50}\"|[\wәғқңөұүһі\-]+(?:\s+[\wәғқңөұүһі\-]+)?)")
_CONSTRUCTION_CTX = re.compile(r"застр|строит|девелоп|генподряд|" + kk_re(r"салушы|құрылыс"))
_AGENCY = re.compile(r"агентств\w*|агент\w*|риелт\w*|риэлт\w*|собственник\w*|посредни\w*|" +
                     kk_re(r"делдал\w*|иесі\w*|агенттіг\w*"))


def dev_key(name: str) -> str:
    toks = [t for t in skeleton(name).split() if t not in _LEGAL]
    return " ".join(toks)


@dataclass
class DevMention:
    name_key: str
    quote: str


_NAME_END_STOP = {"без", "сдал", "сдала", "сдан", "построил", "предлагает", "продает", "продаёт", "в", "на", "и",
                  "с", "по", "до", "от", "для", "салған", "тапсырды", "ұсынады"}


def _name_span(f: str, a: int, b: int, original: str = "") -> tuple[int, int]:
    """Inside f[a:b] keep a quoted name or at most 3 words after an optional legal form.

    Without quotes and without a legal form (ТОО/LLP/АО) the name must start with a capital letter
    in the original text («застройщик Ак Желкен» yes, «от застройщика без банка» no).
    """
    seg = f[a:b]
    q = re.search(r'"([^"]{2,50})"', seg)
    if q:
        return a + q.start(), a + q.end()
    toks = list(re.finditer(r"[\wәғқңөұүһі\-]+", seg))
    i = 0
    if toks and skeleton(toks[0].group(0)) in _LEGAL:
        i = 1
    elif toks and original and not original[a + toks[0].start()].isupper():
        return a, a
    keep = []
    for t in toks[i:i + 3]:
        if t.group(0) in _NAME_END_STOP:
            break
        keep.append(t)
    if not keep:
        return a, a
    return a + toks[0].start(), a + keep[-1].end()


def developer_mentions(text: str, known_developers: list[str]) -> list[DevMention]:
    """Developers explicitly named in the text, each with an exact-substring quote."""
    f = fold(text)
    out: list[DevMention] = []

    def seen_like(key: str) -> bool:
        return any(same_key(key, m.name_key) for m in out)

    def add(name_a: int, name_b: int, quote_a: int):
        key = dev_key(f[name_a:name_b])
        if not key or seen_like(key):
            return
        out.append(DevMention(key, text[quote_a:name_b]))

    for m in _DEV_INTRO.finditer(f):
        na, nb = _name_span(f, m.start(1), m.end(1), text)
        if nb <= na or _AGENCY.search(f[na:nb]):
            continue
        add(na, nb, m.start())
    for m in _TOO.finditer(f):
        ss, se = sentence_span(text, m.start())
        if not _CONSTRUCTION_CTX.search(f[ss:se]) or _AGENCY.search(f[max(ss, m.start() - 30):m.end()]):
            continue
        na, nb = _name_span(f, m.start(), m.end())
        add(na, nb, m.start())
    # dictionary of developers from the registry: whole-token occurrence of the full key
    toks = [(skeleton(t.group(0)), t.start(), t.end()) for t in re.finditer(r"[\wәғқңөұүһі]+", f)]
    for d in known_developers:
        k = dev_key(d)
        if not k or len(k) < 4 or seen_like(k):
            continue
        kt = k.split()
        for i in range(len(toks) - len(kt) + 1):
            if [t[0] for t in toks[i:i + len(kt)]] == kt:
                a, b = toks[i][1], toks[i + len(kt) - 1][2]
                ss, _ = sentence_span(text, a)
                if not _AGENCY.search(f[max(ss, a - 30):a]):
                    add(a, b, a)
                break
    return out


_GENERIC = {"stroy", "stroi", "development", "devlopment", "invest", "kurylys", "grup", "holding",
            "kazakhstan", "kz", "kompani", "construction", "building", "bilding", "servis", "plus"}


def same_key(a: str, b: str, threshold: float = 85) -> bool:
    at, bt = a.split(), b.split()
    if not at or not bt:
        return True
    sa, sb = set(at), set(bt)
    if sa <= sb or sb <= sa:
        return True
    sa2, sb2 = sa - _GENERIC, sb - _GENERIC
    if sa2 and sb2 and (sa2 <= sb2 or sb2 <= sa2):
        return True
    short, long_ = (at, bt) if len(at) <= len(bt) else (bt, at)
    n = len(short)
    js = " ".join(short)
    return any(fuzz.ratio(js, " ".join(long_[i:i + n])) >= threshold for i in range(len(long_) - n + 1))


def same_developer(a_key: str, registry_developer: str) -> bool:
    b = dev_key(registry_developer)
    if not a_key or not b:
        return True  # cannot compare → no mismatch claimed
    return same_key(a_key, b)


def detect_developer_mismatch(text: str, registry_developer: str, known_developers: list[str]) -> Optional[DevMention]:
    if not registry_developer:
        return None
    for m in developer_mentions(text, known_developers):
        if not same_developer(m.name_key, registry_developer):
            return m
    return None
