"""Deterministic advice templates (CLAUDE.md §11). Russian here, Kazakh in advice_kk.py.

Structure: 1–2 sentences of conclusion + 3–5 concrete questions to the developer/seller.
No LLM, nothing invented: every fact in the text comes from the prediction itself.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Optional

from . import advice_kk
from .models import SCHEMES

COMPLETED_RU = "Дом введён. Проверка долевого строительства неприменима."

SCHEME_RU = {
    "preliminary_contract": "предварительный договор",
    "early_booking": "платную бронь",
    "direct_installment": "рассрочку напрямую застройщику до ввода дома",
    "share_scheme": "паевую/долевую схему вне ДДУ",
}
BASIS_RU = {
    "permit": "разрешение на привлечение денег дольщиков",
    "guarantee": "гарантия Единого оператора жилищного строительства",
}
MISSING_RU = {
    "name": "название ЖК",
    "building": "номер корпуса/блока/очереди",
    "address": "адрес корпуса (микрорайон или улица и номер дома)",
    "price": "полную цену квартиры",
    "area": "площадь квартиры",
}

Q_RU = {
    "address": "Какой точный адрес и номер корпуса/очереди у продаваемой квартиры?",
    "building": "Какой номер корпуса/блока? В реестре у этого ЖК их несколько.",
    "building_one": "Какой номер корпуса/блока? Подтвердите его документом: без номера корпуса нельзя сверить основание "
                    "по реестру.",
    "contract": "Какой договор вы подпишете (ДДУ с гарантией, договор купли-продажи) и кто в нём сторона-продавец?",
    "payment": "Какую сумму, кому и на какой счёт нужно перечислить — застройщику, в банк (эскроу) или посреднику?",
    "basis": "Назовите документ-основание: разрешение акимата на привлечение денег дольщиков или гарантию "
             "Единого оператора — номер и дату.",
    "developer": "Почему застройщик в объявлении отличается от застройщика в реестре? Покажите договор, "
                 "по которому продавец вправе продавать квартиры этого дома.",
    "price": "Почему цена ниже рынка? Какова полная стоимость квартиры и что в неё не входит?",
    "fullprice": "Какова полная стоимость квартиры и её площадь?",
    "completed": "Покажите акт ввода дома в эксплуатацию и документы, подтверждающие право продавца на квартиру.",
    "problem": "Какие сроки завершения строительства и кто сейчас достраивает дом?",
}


@dataclass
class AdviceCtx:
    risk: str
    flags: list[str]
    match_status: str
    complex_id: Optional[str] = None
    complex_label: Optional[str] = None
    source_ref: Optional[str] = None
    construction_status: str = "unknown"
    basis_status: str = "unknown"
    date: Optional[dt.date] = None
    registry_date: Optional[dt.date] = None
    price_kind: str = "unknown"
    area_m2: Optional[float] = None
    anomaly: object = None
    dev_text: Optional[str] = None
    dev_registry: Optional[str] = None
    lookup_keys: dict = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    building_missing: bool = False
    candidate_label: Optional[str] = None     # single registry candidate without a building binding (brief §4.2)


def fmt_money(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ")


def fmt_date(d: Optional[dt.date]) -> str:
    return d.strftime("%d.%m.%Y") if d else "дату объявления"


def obj_ru(c: AdviceCtx) -> str:
    if c.complex_label and c.complex_label != c.complex_id:
        return f"«{c.complex_label}» ({c.complex_id})"
    return c.complex_id or "объект"


def keys_str(keys: dict) -> str:
    return ", ".join(f"{k}: {v}" for k, v in keys.items()) or "—"


def questions(c: AdviceCtx) -> list[str]:
    q: list[str] = []
    fl = set(c.flags)
    if "completed" in fl:
        q.append("completed")
        if "developer_mismatch" in fl:
            q.append("developer")
        if "price_anomaly" in fl:
            q.append("price")
        q += ["payment", "address"]
    else:
        if c.building_missing or "building" in c.missing:
            q.append("building_one" if c.candidate_label else "building")
        if "developer_mismatch" in fl:
            q.append("developer")
        if "price_anomaly" in fl:
            q.append("price")
        if c.construction_status == "problem":
            q.append("problem")
        q += ["basis", "contract", "payment"]
        if "address" in c.missing or c.match_status != "matched":
            q.insert(0, "address")
        if c.price_kind != "full" and c.risk in ("green", "insufficient_data"):
            q.append("fullprice")
    out: list[str] = []
    for k in q:
        if k not in out:
            out.append(k)
    if len(out) < 3:
        for k in ("address", "contract", "payment", "basis"):
            if k not in out:
                out.append(k)
            if len(out) >= 3:
                break
    return out[:5]


def _reasons_ru(c: AdviceCtx) -> list[str]:
    fl = set(c.flags)
    r = []
    if "no_permit" in fl:
        r.append(f"по реестру на {fmt_date(c.date)} у {obj_ru(c)} нет основания для привлечения денег дольщиков"
                 + (f" (запись {c.source_ref})" if c.source_ref else ""))
    if c.construction_status == "problem":
        r.append("объект отмечен в реестре как проблемный")
    if "price_anomaly" in fl and c.anomaly is not None:
        a = c.anomaly
        r.append(f"цена за м² {fmt_money(a.price_per_m2)} ₸ ниже 75% медианы района "
                 f"{fmt_money(a.median_kzt_m2)} ₸ за {a.month}")
    if "developer_mismatch" in fl:
        r.append(f"в объявлении назван застройщик «{c.dev_text}», а в реестре — «{c.dev_registry}»")
    sch = [SCHEME_RU[s] for s in SCHEMES if s in fl]
    if sch and "no_permit" not in fl and c.risk == "yellow":
        r.append("продавец предлагает " + ", ".join(sch) + " — до ввода дома это допустимо только по ДДУ "
                 "с подтверждённым основанием")
    return r


def build_ru(c: AdviceCtx) -> str:
    fl = set(c.flags)
    sch = [SCHEME_RU[s] for s in SCHEMES if s in fl]
    if "completed" in fl:
        head = COMPLETED_RU
        if c.risk == "yellow":
            head += " Но есть что проверить: " + "; ".join(_reasons_ru(c)) + "."
    elif c.risk == "red":
        head = (f"Высокий риск: по реестру на {fmt_date(c.date)} у {obj_ru(c)} нет документа-основания для "
                f"привлечения денег дольщиков (запись {c.source_ref}), а продавец предлагает {', '.join(sch)}. "
                "Не переводите деньги, пока не получите ответы на вопросы ниже.")
    elif c.risk == "yellow":
        head = "Нужна проверка: " + "; ".join(_reasons_ru(c)) + "."
    elif c.risk == "green":
        head = (f"Основание подтверждено: по реестру на {fmt_date(c.date)} {obj_ru(c)} строится, основание — "
                f"{BASIS_RU.get(c.basis_status, c.basis_status)} (запись {c.source_ref}). "
                "Явных признаков риска в тексте не найдено; сверьте документы перед оплатой.")
        if c.building_missing:
            head += " Номер корпуса в объявлении не указан — уточните его."
    elif c.match_status == "not_found":
        head = (f"Объект не найден в реестре (реестр на {fmt_date(c.registry_date or c.date)}). "
                f"Ключи поиска: {keys_str(c.lookup_keys)}. Запросите у продавца точные реквизиты корпуса.")
    else:
        miss = ", ".join(MISSING_RU[m] for m in c.missing if m in MISSING_RU) or "данные о корпусе"
        if c.candidate_label:
            head = (f"Недостаточно данных для проверки: в реестре найден «{c.candidate_label}», но в объявлении не "
                    f"указан корпус — без него проверить основание нельзя. Уточните: {miss}.")
        else:
            head = f"Недостаточно данных для проверки. Уточните: {miss}."
    if sch and c.risk == "insufficient_data":
        head += f" Продавец предлагает {', '.join(sch)} — не платите до проверки корпуса."
    qs = questions(c)
    return head + "\nВопросы продавцу:\n" + "\n".join(f"{i}. {Q_RU[k]}" for i, k in enumerate(qs, 1))


def build(c: AdviceCtx) -> tuple[str, str]:
    return build_ru(c), advice_kk.build_kk(c, questions(c))
