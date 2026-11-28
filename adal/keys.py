"""Extraction of lookup keys from free text (CLAUDE.md §6).

Shared by the listing side (matching.py) and the registry side (registry.py), so both are
parsed with exactly the same rules.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .normalize import fold, kk_re, skeleton, strip_name_stopwords

W = r"[\wәғқңөұүһі]"

# --------------------------------------------------------------- building designators
# canonical kinds: "bld" (корпус/блок/башня/секция/мұнара) and "phase" (очередь/кезек)
_KIND_WORDS = {
    "bld": [r"корпус\w*", r"корп\.?", r"блок\w*", r"башн\w*", r"секци\w*", r"литер\w*",
            kk_re(r"мұнара\w*"), r"tower", r"block", r"korpus\w*"],
    "phase": [r"очеред\w*", r"оч\.", kk_re(r"кезе[кг]\w*"), r"phase"],
}
_ORD_WORDS = {
    "1": ["перв", kk_re("бірінші"), "1-"], "2": ["втор", kk_re("екінші")],
    "3": ["трет", kk_re("үшінші")], "4": ["четверт", "четвёрт", kk_re("төртінші")],
    "5": ["пят", kk_re("бесінші")], "6": ["шест", kk_re("алтыншы")],
    "7": ["седьм", kk_re("жетінші")], "8": ["восьм", kk_re("сегізінші")],
    "9": ["девят", kk_re("тоғызыншы")], "10": ["десят", kk_re("оныншы")],
}
_NUM = r"(\d{1,3}(?:\s?[а-яa-z](?![\wәғқңөұүһі]))?|[а-гa-d](?![\wәғқңөұүһі]))"


def _kind_alt(kind: str) -> str:
    return "(?:" + "|".join(_KIND_WORDS[kind]) + ")"


_DESIG_RES: list[tuple[str, re.Pattern, str]] = []
for _k in _KIND_WORDS:
    ka = _kind_alt(_k)
    # «корпус 1», «блок №2», «корпус Б»
    _DESIG_RES.append((_k, re.compile(rf"(?<!{W}){ka}\s*(?:№|n|#)?\s*{_NUM}"), "num_after"))
    # «2-й корпус», «1 корпус», «2-ші блок», «2 кезек»
    _DESIG_RES.append((_k, re.compile(
        rf"(?<![\w.,])(\d{{1,3}})\s*-?\s*(?:й|я|ая|ый|ой|ое|ий|ши|ші|шы|інші|ынші|нші|ыншы)?\s+{ka}"), "num_before"))
    # «вторая башня», «екінші блок»
    for num, stems in _ORD_WORDS.items():
        alt = "|".join(stems)
        _DESIG_RES.append((_k, re.compile(rf"(?<!{W})(?:{alt}){W}*\s+{ka}"), "ord:" + num))


def _norm_num(s: str) -> str:
    return skeleton(s).replace(" ", "")


@dataclass
class Designator:
    kind: str
    num: str
    start: int
    end: int


def extract_designators(text: str) -> list[Designator]:
    f = fold(text)
    out: list[Designator] = []
    taken: list[tuple[int, int]] = []
    for kind, rx, mode in _DESIG_RES:
        for m in rx.finditer(f):
            if any(not (m.end() <= a or m.start() >= b) for a, b in taken):
                continue
            num = mode[4:] if mode.startswith("ord:") else _norm_num(m.group(1))
            if not num:
                continue
            out.append(Designator(kind, num, m.start(), m.end()))
            taken.append((m.start(), m.end()))
    out.sort(key=lambda d: d.start)
    return out


# --------------------------------------------------------------- address
_MKR_WORD = kk_re(r"(?:мкрн?\.?|микрорайон\w*|микр\.|м-н|ш\.\s?а\.|шағын\s*аудан\w*|mkr)")
_MKR_RES = [
    re.compile(rf"(?<![\w.])(\d{{1,3}})(?:\s?([а-яa-z])(?!{W}))?\s*-?\s*{_MKR_WORD}"),
    re.compile(rf"(?<!{W}){_MKR_WORD}\s*(\d{{1,3}})(?:\s?([а-яa-z])(?!{W}))?"),
]
_HOUSE_WORD = kk_re(r"(?:дом|д\.|үй|здание|здания|ғимарат\w*|house|uy)")
_HOUSE_RES = [
    re.compile(rf"(?<!{W}){_HOUSE_WORD}\s*(?:№\s*)?(\d{{1,4}}(?:\s?[а-яa-z](?!{W}))?(?:/\d{{1,3}})?)"),
    re.compile(rf"(?<![\w.,])(\d{{1,4}}(?:/\d{{1,3}})?)\s*-?\s*(?:{kk_re('үй')}|дом)(?!{W})"),
    # «ул. Абая 12», «Абай көшесі, 12»
    re.compile(rf"(?<!{W})(?:ул\.|улица|улице|пр\.|просп\.|проспект\w*)\s*[а-яәғқңөұүһіa-z][\w\-]+,?\s+(\d{{1,4}}(?:/\d{{1,3}})?)(?!{W})"),
    re.compile(rf"[а-яәғқңөұүһіa-z][\w\-]+\s+" + kk_re("(?:көшесі|даңғылы)") + rf",?\s+(\d{{1,4}}(?:/\d{{1,3}})?)(?!{W})"),
]
_STREET_RE = re.compile(
    rf"(?<!{W})(?:ул\.|улица|улице|пр\.|просп\.|проспект\w*)\s*([а-яәғқңөұүһіa-z][\w\-]+)"
    rf"|([а-яәғқңөұүһіa-z][\w\-]+)\s+" + kk_re("(?:көшесі|даңғылы)"))


def extract_mkr(text: str) -> list[str]:
    f = fold(text)
    out = []
    for rx in _MKR_RES:
        for m in rx.finditer(f):
            key = "mkr:" + m.group(1) + (skeleton(m.group(2)) if m.group(2) else "")
            if key not in out:
                out.append(key)
    return out


def extract_houses(text: str) -> list[str]:
    f = fold(text)
    out = []
    for rx in _HOUSE_RES:
        for m in rx.finditer(f):
            h = m.group(1).replace(" ", "")
            if "/" not in h:
                h = skeleton(h).replace(" ", "")
            if h and h not in out:
                out.append(h)
    return out


def extract_streets(text: str) -> list[str]:
    f = fold(text)
    out = []
    for m in _STREET_RE.finditer(f):
        name = m.group(1) or m.group(2)
        if name:
            sk = skeleton(name)
            if sk and sk not in out:
                out.append(sk)
    return out


# --------------------------------------------------------------- BIN
_BIN_RE = re.compile(r"(?<!\d)\d{12}(?!\d)")


def extract_bins(text: str) -> list[str]:
    return list(dict.fromkeys(_BIN_RE.findall(text or "")))


# --------------------------------------------------------------- complex name mentioned with a marker
_U = "A-ZА-ЯЁӘҒҚҢӨҰҮҺІ"
_NAME_STOP = {"корпус", "блок", "очередь", "башня", "мкр", "микрорайон", "дом", "продам", "продаю",
              "продается", "продаётся", "квартира", "квартиру", "в", "на", "от", "за", "сатылады",
              "пәтер", "сатамын", "секция", "кезек", "үй", "ул", "улица"}
_MARKER = r"(?:ЖК|Ж/К|ж\.к\.|жк|Жк|жилой\s+комплекс|жилом\s+комплексе|жилого\s+комплекса|ЖИЛОЙ\s+КОМПЛЕКС|TÜK|ТҮК|ТУК|МЖК)"
_NAME_AFTER_QUOTED = re.compile(_MARKER + r"\s*[«\"“„']\s*([^«»\"“”„']{2,40}?)\s*[»\"”“']")
_NAME_AFTER = re.compile(_MARKER + r"\s+([" + _U + r"0-9a-zа-яәғқңөұүһі][\w\-’']*(?:\s+[" + _U + r"0-9][\w\-’']*){0,2})")
_NAME_BEFORE = re.compile(
    r"([" + _U + r"][\w\-’']*(?:\s+[" + _U + r"][\w\-’']*){0,2})\s+(?:тұрғын\s+үй\s+кешені\w*|ТҮК|тұрғын\s+кешені\w*|residence|Residence)")


def extract_named_complex(text: str) -> list[str]:
    """Names introduced by an explicit marker («ЖК X», «X тұрғын үй кешені»). Raw strings."""
    out: list[str] = []
    for rx in (_NAME_AFTER_QUOTED, _NAME_AFTER, _NAME_BEFORE):
        for m in rx.finditer(text or ""):
            words = m.group(1).split()
            keep = []
            for w in words:
                if w.lower().strip(".,") in _NAME_STOP:
                    break
                keep.append(w.strip(".,"))
            name = " ".join(keep).strip()
            if name and strip_name_stopwords(name) and name not in out:
                out.append(name)
    return out


@dataclass
class ListingKeys:
    names: list[str] = field(default_factory=list)       # names introduced by a marker
    designators: list[Designator] = field(default_factory=list)
    mkr: list[str] = field(default_factory=list)
    houses: list[str] = field(default_factory=list)
    streets: list[str] = field(default_factory=list)
    bins: list[str] = field(default_factory=list)

    @property
    def full_address(self) -> bool:
        return bool(self.houses) and bool(self.mkr or self.streets)

    def desig_map(self) -> dict[str, set[str]]:
        d: dict[str, set[str]] = {}
        for x in self.designators:
            d.setdefault(x.kind, set()).add(x.num)
        return d


def extract_keys(text: str) -> ListingKeys:
    return ListingKeys(
        names=extract_named_complex(text),
        designators=extract_designators(text),
        mkr=extract_mkr(text),
        houses=extract_houses(text),
        streets=extract_streets(text),
        bins=extract_bins(text),
    )


def remove_spans(text: str, spans: list[tuple[int, int]]) -> str:
    out, last = [], 0
    for a, b in sorted(spans):
        out.append(text[last:a])
        out.append(" ")
        last = b
    out.append(text[last:])
    return "".join(out)
