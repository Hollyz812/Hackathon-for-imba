"""Contract check (CLAUDE.md §17.4): document type, requisites, registry comparison, questions.

Facts only, never a legal verdict: the type of the document (by its title), which requisites were found in
the text (each with an exact quote) and which were not, what the registry row active on the contract date
says (with source_ref), and 3–5 questions. Nothing here says a contract is «законный» or a developer «честный».

* Type: rules over the title (first non-empty lines) and the first paragraphs, ru + kk; the LLM is only a
  fallback when the rules find nothing, and its answer is kept only if its quote is an exact span of the text.
* Developer BIN: only a 12-digit number labelled БИН / BIN / БСН (a buyer's ИИН / ЖСН is never taken).
* Registry: the object is matched by name / address (adal.matching) with every 12-digit number masked out,
  otherwise by the developer BIN if it belongs to exactly one complex. The row is the one active on the
  contract date (from the text), otherwise on today.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Optional

from pydantic import BaseModel, Field

from .flags_rules import dev_key, developer_mentions, same_developer
from .keys import extract_keys
from .matching import Matcher
from .normalize import fold, kk_re, sentence_span
from .registry import Registry

CONTRACT_TYPES = ("equity_participation", "preliminary_sale", "booking", "investment_or_share", "sale", "unknown")
PRE_COMPLETION_TYPES = ("equity_participation", "preliminary_sale", "booking", "investment_or_share")

HEADER_LINES = 3          # «заголовок»: first non-empty lines
BODY_CHARS = 2500         # «первые абзацы»
DATE_ZONE_LINES = 8       # contract date is looked for near the top

# -------------------------------------------------------------------------------------------- labels
# TODO(kk-review): every Kazakh string in this file
TYPE_LABEL = {
    "equity_participation": ("Договор о долевом участии (ДДУ)", "Үлестік қатысу туралы шарт"),
    "preliminary_sale": ("Предварительный договор купли-продажи", "Алдын ала сатып алу-сату шарты"),
    "booking": ("Договор бронирования", "Брондау шарты"),
    "investment_or_share": ("Инвестиционный / паевой договор", "Инвестициялық / пайлық шарт"),
    "sale": ("Договор купли-продажи готового жилья", "Дайын тұрғын үйді сатып алу-сату шарты"),
    "unknown": ("Тип документа не определён", "Құжат түрі анықталмады"),
}
REQ_LABEL = {
    "developer_name": ("Застройщик / продавец (ТОО, АО)", "Құрылыс салушы / сатушы (ЖШС, АҚ)"),
    "developer_bin": ("БИН застройщика", "Құрылыс салушының БСН"),
    "contract_date": ("Дата договора", "Шарт күні"),
    "object": ("Объект: ЖК, корпус, адрес", "Нысан: ТҮК, корпус, мекенжай"),
    "basis_ref": ("Основание: разрешение на привлечение денег или гарантия Единого оператора",
                  "Негіз: ақша тартуға рұқсат немесе Бірыңғай оператордың кепілдігі"),
}
BASIS_LABEL = {"permit": ("разрешение на привлечение денег", "ақша тартуға рұқсат"),
               "guarantee": ("гарантия Единого оператора", "Бірыңғай оператордың кепілдігі"),
               "confirmed_absent": ("основание отсутствует", "негіз жоқ"),
               "unknown": ("нет данных", "дерек жоқ")}
STATUS_LABEL = {"building": ("строится", "салынуда"), "problem": ("проблемный", "проблемалы"),
                "completed": ("введён", "пайдалануға берілген"), "unknown": ("нет данных", "дерек жоқ")}


def required(contract_type: str) -> tuple[str, ...]:
    """Requisites expected in the text for this type (documented in README)."""
    base = ("developer_name", "developer_bin", "contract_date", "object")
    return base + (("basis_ref",) if contract_type in PRE_COMPLETION_TYPES else ())


# -------------------------------------------------------------------------------------------- models
class Quote(BaseModel):
    kind: str                     # type | developer | bin | date | permit | guarantee
    quote: str
    start: int
    end: int


class BasisRef(BaseModel):
    kind: str                     # permit | guarantee
    quote: str
    number: Optional[str] = None
    date: Optional[str] = None


class RegistryCheck(BaseModel):
    field: str                    # developer_bin | developer | basis
    contract: Optional[str] = None
    registry: Optional[str] = None
    same: Optional[bool] = None   # None = cannot be compared
    source_ref: Optional[str] = None


class ContractCheck(BaseModel):
    contract_type: str = "unknown"
    type_quote: Optional[str] = None
    type_source: Optional[str] = None          # title | body | llm
    developer_name: Optional[str] = None
    developer_bin: Optional[str] = None
    contract_date: Optional[str] = None        # from the text (ISO)
    check_date: str = ""                       # registry date used (contract date or today)
    registry_complex_id: Optional[str] = None
    registry_via: Optional[str] = None         # name_address | bin
    registry: Optional[dict] = None            # active row facts on check_date
    registry_checks: list[RegistryCheck] = Field(default_factory=list)
    basis_refs_found: list[BasisRef] = Field(default_factory=list)
    found: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    quotes: list[Quote] = Field(default_factory=list)
    questions_ru: list[str] = Field(default_factory=list)
    questions_kk: list[str] = Field(default_factory=list)


# -------------------------------------------------------------------------------------------- type rules
_W = r"[\wәғқңөұүһі\-]"
TYPE_PATTERNS: list[tuple[str, str]] = [
    ("preliminary_sale", r"предварительн\w*\s+договор\w*(?:\s+купли\s*-?\s*продажи)?|договор\w*\s+о\s+намерени\w*|"
     + kk_re(r"алдын\s*-?\s*ала\s+") + r"(?:" + _W + r"+\s+){0,3}" + kk_re(r"шарт\w*")),   # _W outside kk_re
    ("equity_participation", r"договор\w*\s+(?:о\s+)?долев\w*\s+участи\w*(?:\s+в\s+жилищном\s+строительстве)?|"
     r"(?<!\w)дду(?!\w)|" + kk_re(r"(?:тұрғын\s+үй\s+құрылысына\s+)?үлестік\s+қатысу\s+туралы\s+шарт\w*")),
    ("booking", r"договор\w*\s+(?:о\s+)?(?:бронировани|резервировани)\w*|соглашени\w*\s+о\s+(?:бронировани|резервировани)\w*|"
     + kk_re(r"брондау\s+(?:туралы\s+)?(?:шарт|келісім)\w*")),
    ("investment_or_share", r"инвестиционн\w*\s+договор\w*|договор\w*\s+(?:об?\s+)?инвестировани\w*|"
     r"договор\w*\s+(?:о\s+)?паев\w*\s+(?:участи|взнос)\w*|договор\w*\s+о\s+совместной\s+деятельности|"
     + kk_re(r"инвестициялық\s+шарт\w*|инвестициялау\s+туралы\s+шарт\w*|пайлық\s+(?:жарна|қатысу)\w*\s+туралы\s+шарт\w*|"
             r"бірлескен\s+қызмет\s+туралы\s+шарт\w*")),
    ("sale", r"договор\w*\s+купли\s*-?\s*продажи|" + kk_re(r"сатып\s+алу\s*-?\s*сату\s+шарт\w*")),
]
_TYPE_RX = [(t, re.compile(rx)) for t, rx in TYPE_PATTERNS]
_NEG_BEFORE = re.compile(r"не\s+(?:является|являются|признается|признаётся|относится)\s*$|(?<!\w)не\s+$")
_NEG_AFTER = re.compile(kk_re(r"^[^.\n]{0,40}?(?:табылмайды|емес)(?!\w)"))    # kk: «… шарт болып табылмайды»


def _header_end(text: str, lines: int = HEADER_LINES) -> int:
    n, pos = 0, 0
    for m in re.finditer(r"[^\n]*\n?", text):
        if not m.group(0):
            break
        if m.group(0).strip():
            n += 1
        pos = m.end()
        if n >= lines:
            break
    return pos


def type_matches(text: str) -> list[tuple[str, int, int]]:
    """All non-negated type phrases (type, start, end), shorter ones inside a longer phrase dropped."""
    f = fold(text)
    found = []
    for t, rx in _TYPE_RX:
        for m in rx.finditer(f[:BODY_CHARS]):
            ss, se = sentence_span(text, m.start())
            if _NEG_BEFORE.search(f[max(ss, m.start() - 40):m.start()]) or _NEG_AFTER.search(f[m.end():se]):
                continue
            found.append((t, m.start(), m.end()))
    keep = [x for x in found if not any(y is not x and y[1] <= x[1] and x[2] <= y[2] and (y[2] - y[1]) > (x[2] - x[1])
                                        for y in found)]
    return sorted(keep, key=lambda x: x[1])


def detect_type(text: str) -> tuple[str, Optional[tuple[int, int]], Optional[str]]:
    """(type, span of the type quote, source: title | body); unknown → (unknown, None, None)."""
    ms = type_matches(text)
    if not ms:
        return "unknown", None, None
    he = _header_end(text)
    in_title = [m for m in ms if m[1] < he]
    t, a, b = (in_title or ms)[0]
    return t, (a, b), "title" if in_title else "body"


# -------------------------------------------------------------------------------------------- LLM fallback
CONTRACT_PROMPT_VERSION = "contract-v1"
CONTRACT_SYSTEM = """You classify the TYPE of a Russian/Kazakh document about buying an apartment (Kazakhstan) by its title
and first paragraphs. Types:
- equity_participation: «договор о долевом участии в жилищном строительстве» / «үлестік қатысу туралы шарт».
- preliminary_sale: a preliminary purchase contract, «договор о намерениях» / «алдын ала шарт».
- booking: booking / reservation contract or agreement / «брондау».
- investment_or_share: investment, share (паевой), joint-activity contract / «инвестициялық», «пайлық».
- sale: purchase contract of a finished apartment («договор купли-продажи квартиры», «сатып алу-сату шарты»).
- unknown: anything else or not clear.
Do not judge legality. Return ONLY JSON: {"contract_type": "<code>", "quote": "<exact span copied from the text that
names the document type>"}. The quote must be copied character-for-character. If unknown, quote is ""."""


def llm_type(text: str, cfg=None) -> tuple[str, Optional[tuple[int, int]]]:
    """Fallback layer; any failure or an unverifiable quote → unknown."""
    from . import flags_llm
    cfg = cfg or flags_llm.LLMConfig.from_env()
    head = text[:BODY_CHARS]
    items = flags_llm.cache_get(cfg, head, CONTRACT_PROMPT_VERSION) if cfg.model else None
    if items is None:
        if not cfg.enabled:
            return "unknown", None
        try:
            raw = flags_llm.complete(cfg, CONTRACT_SYSTEM, [{"role": "user", "content": head}])
            m = re.search(r"\{.*\}", raw, re.S)
            obj = json.loads(m.group(0)) if m else {}
            items = [obj] if isinstance(obj, dict) else []
            flags_llm.cache_put(cfg, head, items, CONTRACT_PROMPT_VERSION)
        except Exception:  # noqa: BLE001
            return "unknown", None
    for it in items:
        t, q = it.get("contract_type"), it.get("quote")
        if t in CONTRACT_TYPES and t != "unknown" and isinstance(q, str):
            span = flags_llm.locate_quote(head, q)
            if span:
                a = head.find(span)
                return t, (a, a + len(span))
    return "unknown", None


# -------------------------------------------------------------------------------------------- requisites
_ENTITY = re.compile(
    r"(?<!\w)(?:тоо|ао|ооо|товарищество\s+с\s+ограниченной\s+ответственностью|акционерное\s+общество)\s*\"([^\"\n]{2,60})\"|"
    r"\"([^\"\n]{2,60})\"\s*(?:жшс|ақ|жауапкершілігі\s+шектеулі\s+серіктестігі|акционерлік\s+қоғам\w*)(?!\w)")
_ROLE_DEV = re.compile(r"\"\s*(?:застройщик|уполномоченн\w*\s+компани\w*|продав\w*|компани\w*|исполнител\w*|" +
                       kk_re(r"құрылыс\s+салушы|сатушы|уәкілетті\s+компания|орындаушы") + r")\s*\"")
_PARTY_END = re.compile(r"граждан\w*|физическ\w*\s+лиц\w*|" + kk_re(r"азамат\w*|жеке\s+тұлға\w*"))
_OPERATOR = re.compile(r"единого\s+оператор|единый\s+оператор|жилищн\w*\s+компани|" + kk_re(r"бірыңғай\s+оператор"))
_BIN = re.compile(r"(?<!\w)(?:бин|bin|бсн)\s*[:№]?\s*(\d{12})(?!\d)")
_ANY12 = re.compile(r"(?<!\d)\d{12}(?!\d)")


def find_developer(text: str, known_developers: list[str]) -> Optional[tuple[str, int, int]]:
    """(name, start, end) of the legal entity that is the developer / seller party."""
    f = fold(text)
    ents = list(_ENTITY.finditer(f))
    for i, m in enumerate(ents):
        nxt = ents[i + 1].start() if i + 1 < len(ents) else len(f)
        tail = f[m.end():min(nxt, m.end() + 250)]
        cut = _PARTY_END.search(tail)
        if _ROLE_DEV.search(tail[:cut.start()] if cut else tail):
            return text[m.start():m.end()], m.start(), m.end()
    for m in ents:
        ss, se = sentence_span(text, m.start())
        if not _OPERATOR.search(f[ss:se]):
            return text[m.start():m.end()], m.start(), m.end()
    for dm in developer_mentions(text, known_developers):
        a = text.find(dm.quote)
        if a >= 0:
            return dm.quote, a, a + len(dm.quote)
    return None


def find_bin(text: str, near: Optional[int] = None) -> Optional[tuple[str, int, int]]:
    """Labelled BIN only; the one right after the developer name wins."""
    f = fold(text)
    ms = list(_BIN.finditer(f))
    if not ms:
        return None
    if near is not None:
        after = [m for m in ms if 0 <= m.start() - near <= 150]
        if after:
            ms = after
    m = ms[0]
    return m.group(1), m.start(), m.end()


_RU_MONTHS = ["январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр"]
_KK_MONTHS = ["қаңтар", "ақпан", "наурыз", "сәуір", "мамыр", "маусым", "шілде", "тамыз", "қыркүйек", "қазан", "қараша",
              "желтоқсан"]
_D_NUM = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")
_D_RU = re.compile(r"\"?(\d{1,2})\"?\s+(январ|феврал|марта?|апрел|мая|июн|июл|августа?|сентябр|октябр|ноябр|декабр)\w*\s+(\d{4})")
_D_KK = re.compile(r"(\d{4})\s*(?:" + kk_re("жылғы") + r"|ж\.)?\s*\"?(\d{1,2})\"?\s+(" +
                   "|".join(kk_re(m) for m in _KK_MONTHS) + r")\w*")


def _mk_date(y: str, mth: int, d: str) -> Optional[dt.date]:
    try:
        return dt.date(int(y), mth, int(d))
    except ValueError:
        return None


def find_date(text: str, skip: list[tuple[int, int]] = ()) -> Optional[tuple[dt.date, int, int]]:
    """The contract date near the top (first DATE_ZONE_LINES lines), outside basis-reference spans."""
    f = fold(text)
    zone = _header_end(text, DATE_ZONE_LINES)
    cands = []
    for m in _D_NUM.finditer(f[:zone]):
        cands.append((m.start(), m.end(), _mk_date(m.group(3), int(m.group(2)), m.group(1))))
    for m in _D_RU.finditer(f[:zone]):
        mi = next(i for i, p in enumerate(_RU_MONTHS) if m.group(2).startswith(p)) + 1
        cands.append((m.start(), m.end(), _mk_date(m.group(3), mi, m.group(1))))
    for m in _D_KK.finditer(f[:zone]):
        mi = next(i for i, p in enumerate(_KK_MONTHS) if re.fullmatch(kk_re(p), m.group(3))) + 1
        cands.append((m.start(), m.end(), _mk_date(m.group(1), mi, m.group(2))))
    for a, b, d in sorted(cands):
        if d and not any(sa <= a < sb for sa, sb in skip):
            return d, a, b
    return None


_PERMIT = re.compile(r"разрешени\w*\s+на\s+привлечени\w*\s+(?:денег|денежных\s+средств)(?:\s+дольщиков)?|" +
                     kk_re(r"(?:үлескерлерд\w*\s+)?ақша\w*\s+тартуға\s+рұқсат\w*"))
_GUARANTEE = re.compile(r"гарант\w*\s+(?:\w+\s+){0,3}?единого\s+оператора|договор\w*\s+гарантировани\w*|"
                        r"единый\s+оператор\w*[^.\n]{0,80}?гарант\w*|" +
                        kk_re(r"бірыңғай\s+оператор\w*[^.\n]{0,80}?кепілд\w*|кепілд\w*[^.\n]{0,40}?бірыңғай\s+оператор\w*"))
_NUMBER = re.compile(r"№\s*([\wәғқңөұүһі][\wәғқңөұүһі./\-]*[\wәғқңөұүһі])")


def find_basis(text: str) -> list[tuple[BasisRef, int, int]]:
    f = fold(text)
    out = []
    taken: list[tuple[int, int]] = []
    for kind, rx in (("guarantee", _GUARANTEE), ("permit", _PERMIT)):
        for m in rx.finditer(f):
            if any(a <= m.start() < b for a, b in taken):
                continue
            _, se = sentence_span(text, m.start())
            end = m.end()
            num = dat = None
            nm = _NUMBER.search(f, m.end(), se)
            if nm and nm.start() - m.end() <= 80:
                num, end = text[nm.start(1):nm.end(1)], nm.end()
            dm = _D_NUM.search(f, m.end(), se)
            if dm and dm.start() - m.end() <= 120:
                d = _mk_date(dm.group(3), int(dm.group(2)), dm.group(1))
                if d:
                    dat, end = d.isoformat(), max(end, dm.end())
            taken.append((m.start(), end))
            out.append((BasisRef(kind=kind, quote=text[m.start():end], number=num, date=dat), m.start(), end))
    return sorted(out, key=lambda x: x[1])


def _norm_ref(s: Optional[str]) -> str:
    return re.sub(r"[\s№]", "", fold(s or "")).upper()


# -------------------------------------------------------------------------------------------- main
def check_contract(text: str, registry: Registry, today: Optional[dt.date] = None, use_llm: bool = True,
                   llm_cfg=None) -> ContractCheck:
    today = today or dt.date.today()
    cc = ContractCheck()
    quotes: list[Quote] = []

    def q(kind: str, a: int, b: int) -> str:
        s = text[a:b]
        quotes.append(Quote(kind=kind, quote=s, start=a, end=b))
        return s

    # type
    t, span, src = detect_type(text)
    if t == "unknown" and use_llm:
        t, span = llm_type(text, llm_cfg)
        src = "llm" if span else None
    cc.contract_type, cc.type_source = t, src
    if span:
        cc.type_quote = q("type", *span)

    # developer, BIN, basis, date
    dev = find_developer(text, registry.developers)
    if dev:
        cc.developer_name = q("developer", dev[1], dev[2])
    b = find_bin(text, dev[2] if dev else None)
    if b:
        cc.developer_bin = b[0]
        q("bin", b[1], b[2])
    basis = find_basis(text)
    for ref, a, e in basis:
        cc.basis_refs_found.append(ref)
        q(ref.kind, a, e)
    d = find_date(text, [(a, e) for _, a, e in basis])
    if d:
        cc.contract_date = d[0].isoformat()
        q("date", d[1], d[2])
    on = d[0] if d else today
    cc.check_date = on.isoformat()

    # registry: object by name / address with 12-digit numbers masked, else by the developer BIN
    masked = _ANY12.sub(lambda m: " " * len(m.group(0)), text)
    mr = Matcher(registry).match(masked)
    keys = extract_keys(masked)
    if mr.status == "matched":
        cc.registry_complex_id, cc.registry_via = mr.complex_id, "name_address"
    elif cc.developer_bin:
        by_bin = [cid for cid, c in registry.complexes.items() if cc.developer_bin in c.bins]
        if mr.candidates:
            by_bin = [c for c in by_bin if c in mr.candidates] or by_bin
        if len(by_bin) == 1:
            cc.registry_complex_id, cc.registry_via = by_bin[0], "bin"
    if cc.registry_complex_id:
        c = registry.complexes[cc.registry_complex_id]
        row = registry.active(c.complex_id, on)
        cc.registry = {"complex_id": c.complex_id, "label": c.label, "on_date": on.isoformat(), "active": row is not None}
        if row is not None:
            cc.registry.update({
                "source_ref": row.source_ref or None, "document_ref": row.document_ref or None,
                "valid_from": row.valid_from.isoformat() if row.valid_from else None,
                "valid_to": row.valid_to.isoformat() if row.valid_to else None,
                "construction_status": row.construction_status, "basis_status": row.basis_status,
                "developer": row.developer or None, "developer_bin": row.developer_bin or None})
            cc.registry_checks = registry_checks(cc, row)

    # found / missing
    found = {"developer_name": bool(cc.developer_name), "developer_bin": bool(cc.developer_bin),
             "contract_date": bool(cc.contract_date),
             "object": bool(cc.registry_complex_id and cc.registry_via == "name_address") or keys.full_address
             or bool(keys.names),
             "basis_ref": bool(cc.basis_refs_found)}
    req = required(t)
    cc.found = [k for k in req if found[k]]
    cc.missing = [k for k in req if not found[k]]
    cc.quotes = sorted(quotes, key=lambda x: x.start)
    cc.questions_ru, cc.questions_kk = questions(cc)
    return cc


def registry_checks(cc: ContractCheck, row) -> list[RegistryCheck]:
    out = []
    src = row.source_ref or None
    if cc.developer_bin and row.developer_bin:
        out.append(RegistryCheck(field="developer_bin", contract=cc.developer_bin, registry=row.developer_bin,
                                 same=cc.developer_bin == row.developer_bin, source_ref=src))
    if cc.developer_name and row.developer:
        out.append(RegistryCheck(field="developer", contract=cc.developer_name, registry=row.developer,
                                 same=same_developer(dev_key(cc.developer_name), row.developer), source_ref=src))
    reg = " ".join(x for x in (row.basis_status, row.document_ref) if x)
    refs = cc.basis_refs_found
    con = "; ".join(" ".join(x for x in (r.kind, r.number, r.date) if x) for r in refs) or None
    same: Optional[bool] = None
    if cc.contract_type == "sale":          # finished housing: the shared-construction basis is not compared
        return out
    if row.basis_status in ("permit", "guarantee"):
        kind = [r for r in refs if r.kind == row.basis_status]
        if kind and row.document_ref and any(r.number for r in kind):
            same = any(_norm_ref(r.number) == _norm_ref(row.document_ref) for r in kind if r.number)
        elif refs and not kind:
            same = False
    elif row.basis_status == "confirmed_absent" and refs:
        same = False
    if refs or row.basis_status != "unknown":
        out.append(RegistryCheck(field="basis", contract=con, registry=reg or None, same=same, source_ref=src))
    return out


def questions(cc: ContractCheck) -> tuple[list[str], list[str]]:
    """3–5 questions to the developer / seller (templates, TODO(kk-review) for kk)."""
    ru: list[str] = []
    kk: list[str] = []

    def add(r: str, k: str):
        if len(ru) < 5:
            ru.append(r)
            kk.append(k)

    t = cc.contract_type
    tl_ru, tl_kk = TYPE_LABEL[t]
    if t in ("preliminary_sale", "booking", "investment_or_share"):
        add(f"Документ назван «{cc.type_quote}». Почему не договор о долевом участии и на каком основании принимаются "
            "деньги до ввода дома: номер и дата разрешения на привлечение денег или договора гарантирования "
            "Единого оператора?",
            f"Құжат «{cc.type_quote}» деп аталған. Неге үлестік қатысу шарты емес және үй пайдалануға берілгенге дейін "
            "ақша қандай негізде алынады: ақша тартуға рұқсаттың немесе Бірыңғай оператордың кепілдік шартының нөмірі "
            "мен күні қандай?")
    elif t == "unknown":
        add("Как называется документ и какой это вид договора (долевое участие, купля-продажа, другое)?",
            "Құжат қалай аталады және бұл шарттың қай түрі (үлестік қатысу, сатып алу-сату, басқа)?")
    reg = cc.registry or {}
    if t in PRE_COMPLETION_TYPES and reg.get("basis_status") == "confirmed_absent":
        add(f"В реестре на {_ru_date(cc.check_date)} у корпуса {reg['label']} основание отсутствует "
            f"({reg.get('source_ref')}). Чем застройщик подтверждает право принимать деньги?",
            f"Тізілімде {_ru_date(cc.check_date)} күні {reg['label']} корпусының негізі жоқ "
            f"({reg.get('source_ref')}). Құрылыс салушы ақша алу құқығын немен растайды?")
    if "basis_ref" in cc.missing and t not in ("preliminary_sale", "booking", "investment_or_share"):
        add("В тексте нет ссылки на основание. Укажите номер и дату разрешения на привлечение денег дольщиков или "
            "договора гарантирования Единого оператора.",
            "Мәтінде негізге сілтеме жоқ. Үлескерлердің ақшасын тартуға рұқсаттың немесе Бірыңғай оператордың "
            "кепілдік шартының нөмірі мен күнін көрсетіңіз.")
    for chk in cc.registry_checks:
        if chk.same is False and chk.field == "developer_bin":
            add(f"В реестре ({chk.source_ref}) у этого корпуса БИН застройщика {chk.registry}, в договоре — "
                f"{chk.contract}. Почему они различаются?",
                f"Тізілімде ({chk.source_ref}) бұл корпустың құрылыс салушысының БСН {chk.registry}, шартта — "
                f"{chk.contract}. Неге әртүрлі?")
        elif chk.same is False and chk.field == "developer":
            add(f"В реестре ({chk.source_ref}) застройщик корпуса — {chk.registry}, в договоре — {chk.contract}. "
                "Кто сторона договора и кто строит дом?",
                f"Тізілімде ({chk.source_ref}) корпустың құрылыс салушысы — {chk.registry}, шартта — {chk.contract}. "
                "Шарттың тарабы кім және үйді кім салады?")
        elif chk.same is False and chk.field == "basis":
            add(f"В реестре на {_ru_date(cc.check_date)} основание: {chk.registry} ({chk.source_ref}). "
                "Каким документом подтверждается основание, указанное в договоре?",
                f"Тізілімде {_ru_date(cc.check_date)} күнгі негіз: {chk.registry} ({chk.source_ref}). "
                "Шартта көрсетілген негіз қандай құжатпен расталады?")
    if "developer_bin" in cc.missing:
        add("Укажите в реквизитах сторон БИН застройщика (12 цифр).",
            "Тараптардың деректемелерінде құрылыс салушының БСН-ін (12 сан) көрсетіңіз.")
    if "developer_name" in cc.missing:
        add("Какое юрлицо (ТОО, АО) является стороной договора со стороны застройщика или продавца?",
            "Құрылыс салушы немесе сатушы тарапынан шарттың тарабы қай заңды тұлға (ЖШС, АҚ)?")
    if not cc.registry_complex_id:
        add("Какой это корпус по реестру: ЖК, номер корпуса или очереди, адрес?",
            "Тізілім бойынша бұл қай корпус: ТҮК, корпус немесе кезек нөмірі, мекенжай?")
    if t == "sale" and reg.get("construction_status") != "completed":
        add("Введён ли дом в эксплуатацию: номер и дата акта ввода?",
            "Үй пайдалануға берілді ме: пайдалануға беру актісінің нөмірі мен күні қандай?")
    add("Кому и на какой счёт перечисляются деньги, какая сумма и в какие сроки?",
        "Ақша кімге және қай шотқа аударылады, қандай сома және қандай мерзімде?")
    if "contract_date" in cc.missing:
        add("Какая дата у договора?", "Шарттың күні қандай?")
    for r, k in (GENERIC_SALE if t == "sale" else GENERIC_QUESTIONS):
        if len(ru) >= 3:
            break
        add(r, k)
    return ru, kk


GENERIC_SALE = [
    ("Есть ли на квартиру обременения (залог, арест) и чем подтверждается их отсутствие?",
     "Пәтерде ауыртпалық (кепіл, тыйым) бар ма және олардың жоқтығы немен расталады?"),
    ("Совпадают ли номер квартиры, площадь и адрес в договоре с документами на квартиру?",
     "Шарттағы пәтер нөмірі, ауданы және мекенжайы пәтер құжаттарымен сәйкес пе?"),
]
GENERIC_QUESTIONS = [   # used only to reach at least 3 questions
    ("Можно ли получить копию документа-основания застройщика до подписания?",
     "Қол қоймас бұрын құрылыс салушының негіз құжатының көшірмесін алуға бола ма?"),
    ("Какие сроки ввода дома и передачи квартиры указаны в договоре?",
     "Шартта үйді пайдалануға беру және пәтерді табыстау мерзімі қандай?"),
]


def _ru_date(iso: str) -> str:
    try:
        return dt.date.fromisoformat(iso).strftime("%d.%m.%Y")
    except ValueError:
        return iso


def validate_contract(cc: ContractCheck, text: str) -> list[str]:
    """Every quote must be an exact substring at its span; type must be known."""
    errs = []
    if cc.contract_type not in CONTRACT_TYPES:
        errs.append(f"unknown contract_type {cc.contract_type!r}")
    for x in cc.quotes:
        if text[x.start:x.end] != x.quote:
            errs.append(f"{x.kind}: quote is not the text at {x.start}:{x.end}")
    for r in cc.basis_refs_found:
        if r.quote not in text:
            errs.append(f"basis {r.kind}: quote not in text")
    if cc.type_quote and cc.type_quote not in text:
        errs.append("type_quote not in text")
    return errs
