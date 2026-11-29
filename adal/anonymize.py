"""Anonymization before anything is stored in the DB (CLAUDE.md §17.6, applied to every stored text — §17.2).

Phones → `<phone>`, links / e-mails / @handles → `<url>`, a person's name after a contact marker
(«звоните Айгуль», «менеджер Иван Петров», «хабарласыңыз: Асқар») → `<name>`.
Legal entities (ТОО/АО/ИП/LLP …) are never replaced: developer names are evidence (§17.2: only legal-entity data).

`Anon.remap(a, b)` maps a span of the original text onto the anonymized one, so evidence quotes stay exact
substrings of the stored text (a quote that touches a replaced fragment is widened to cover it).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

_PHONE = re.compile(
    r"(?<![\d+])(?:\+?7|8)[\s\-.(]*\d{3}[\s\-.)]*\d{3}[\s\-.]*\d{2}[\s\-.]*\d{2}(?!\d)"
    r"|(?<![\d+])\d{3}[\s\-]\d{2}[\s\-]\d{2}(?![\d\s]*\d{3})")
_URL = re.compile(
    r"(?:https?://|www\.)[^\s,;)»\"']*[^\s,;)»\"'.]"
    r"|\b(?:t\.me|wa\.me|instagram\.com|krisha\.kz|olx\.kz)/[^\s,;)»\"']*[^\s,;)»\"'.]"
    r"|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|(?<![\w@])@[A-Za-z][\w]{3,}")
# a profile name after a network word without «@»: «insta: aktau_flats», «инстаграм aktau.flats», «telegram — kv_aktau»
# («тг/tg» is left alone: it is also «тенге»)
_PROFILE = re.compile(r"(?i:\b(?:insta(?:gram)?|инста(?:грам)?|инсте|telegram|телеграм(?:м)?|tiktok|тикток)\b)"
                      r"\s*(?:[:\-—–]\s*|в\s+|\s)@?([A-Za-z][A-Za-z0-9_.]{2,}[A-Za-z0-9_])")
# a number after «тел/телефон/т.» is a phone even when short (local 6-digit numbers)
_PHONE_MARKED = re.compile(r"(?i:\bтел(?:ефон)?\.?|\bт\.|\bwhatsapp|\bватсап)\s*[:\-]?\s*(\+?[\d][\d\s\-()]{4,}\d)")
_LEGAL = r"(?:ТОО|ТОВ|АО|ИП|ЖШС|АҚ|ЖК|LLP|LLC|TOO|ООО)"
_CAP = r"[A-ZА-ЯЁӘҒҚҢӨҰҮҺІ][a-zа-яёәғқңөұүһі]+"
_MARKER = (r"(?:звоните|звонить|пишите|писать|обращаться|обращайтесь|спросить|контакт(?:ы|ное\s+лицо)?|"
           r"менеджер|агент|риелтор|риэлтор|собственник|хозяин|хозяйка|с\s+уважением|"
           r"хабарласыңыз|қоңырау\s+шалыңыз|жазыңыз|байланыс|иесі|менеджер)")
# name right after a phone: needs a comma/dash before it, or ends the line («…, Айгуль», «… — Ерлан»)
_AFTER_PHONE = re.compile(rf"(?:\s*[,\-—–]\s*|[ \t]+(?=\S+[ \t]*(?:$|\n)))(?!{_LEGAL}\b)({_CAP})(?![\w.])",
                          re.MULTILINE)
# capitalised domain words that are never names
_NOT_NAME = {"корпус", "блок", "очередь", "башня", "дом", "квартира", "бронь", "цена", "срочно", "продам", "продаю",
             "сдача", "ипотека", "рассрочка", "торг", "жк", "жилой", "тел", "телефон", "whatsapp", "звоните",
             "пишите", "без", "только", "есть", "все", "документы", "тг", "тенге", "үй", "пәтер", "баға", "бағасы"}
_NAME = re.compile(rf"(?i:{_MARKER})[\s:,\-—–]*(?!{_LEGAL}\b)({_CAP}(?:\s+{_CAP})?)")


@dataclass
class Anon:
    text: str
    spans: list[tuple[int, int, str]] = field(default_factory=list)   # original spans and their tokens

    def _shift(self, pos: int) -> int:
        """Position in the anonymized text of an original position that is not inside a replaced span."""
        d = 0
        for s, e, tok in self.spans:
            if e <= pos:
                d += len(tok) - (e - s)
            else:
                break
        return pos + d

    def remap(self, a: int, b: int) -> tuple[int, int]:
        for s, e, _ in self.spans:
            if s < a < e:
                a = s
            if s < b < e:
                b = e
        na = self._shift(a)
        nb = self._shift(b)
        # b equal to a replaced span's end: _shift counted that span already
        return na, nb


def anonymize(text: str) -> tuple[str, Anon]:
    found: list[tuple[int, int, str]] = []
    for rx, tok in ((_URL, "<url>"), (_PHONE, "<phone>")):
        for m in rx.finditer(text):
            found.append((m.start(), m.end(), tok))
    for m in _PROFILE.finditer(text):
        found.append((m.start(1), m.end(1), "<url>"))
    for m in _PHONE_MARKED.finditer(text):
        found.append((m.start(1), m.end(1), "<phone>"))
    for m in _NAME.finditer(text):
        if m.group(1).split()[0].lower() not in _NOT_NAME:
            found.append((m.start(1), m.end(1), "<name>"))
    # «…+7 701 123 45 67, Айгуль» – a name right after a phone
    for s, e, tok in list(found):
        if tok == "<phone>":
            m = _AFTER_PHONE.match(text, e)
            if m and m.group(1).lower() not in _NOT_NAME:
                found.append((m.start(1), m.end(1), "<name>"))
    found.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    spans: list[tuple[int, int, str]] = []
    for s, e, tok in found:
        if spans and s < spans[-1][1]:
            continue                     # overlaps an earlier (longer) match
        spans.append((s, e, tok))
    out, pos = [], 0
    for s, e, tok in spans:
        out.append(text[pos:s])
        out.append(tok)
        pos = e
    out.append(text[pos:])
    return "".join(out), Anon(text, spans)


def anonymize_prediction(text: str, pred: dict) -> tuple[str, dict]:
    """Anonymized text + a copy of the prediction whose text quotes are exact substrings of it."""
    new_text, out, _ = anonymize_check(text, pred, None)
    return new_text, out


def anonymize_check(text: str, pred: dict, trace: Optional[list] = None) -> tuple[str, dict, Optional[list]]:
    """Anonymized text, prediction and trace (§17.1): quotes are re-anchored to the anonymized text, the quote
    inside a step title is replaced the same way, and titles are anonymized as a last guard."""
    new_text, an = anonymize(text)

    def remap(q: str) -> str:
        i = text.find(q)
        if i < 0:
            return q
        a, b = an.remap(i, i + len(q))
        return new_text[a:b]

    out = dict(pred)
    evs = []
    for e in pred.get("evidence") or []:
        e = dict(e)
        if e.get("type") == "text" and e.get("quote"):
            e["quote"] = remap(e["quote"])
        evs.append(e)
    out["evidence"] = evs
    if trace is None:
        return new_text, out, None
    steps = []
    for st in trace:
        st = dict(st)
        det = dict(st.get("detail") or {})
        q = det.get("quote")
        if q:
            nq = remap(q)
            det["quote"] = nq
            for k in ("title_ru", "title_kk"):
                if st.get(k):
                    st[k] = st[k].replace(q, nq)
        for k in ("title_ru", "title_kk"):
            if st.get(k):
                t, _ = anonymize(st[k])
                if not q or det["quote"] in t:      # never break the quote inside the title
                    st[k] = t
        st["detail"] = det
        steps.append(st)
    return new_text, out, steps
