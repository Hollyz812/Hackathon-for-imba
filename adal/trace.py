"""Check trace (CLAUDE.md §17.1): the order in which the verdict was reached, shown step by step.

Built **only** from data `pipeline` already computed and from the prediction's evidence. Every step either cites
an evidence item (`evidence_ref` = index into `Prediction.evidence`), a registry record (`source_ref` in
`detail`), an exact quote of the text (`detail["quote"]`) or a calculation (numbers in `detail`), or states
that something is absent. The trace is never written to predictions.jsonl.

TODO(kk-review): Kazakh titles to be checked by a native speaker.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field

from .models import SCHEMES, Prediction
from .price import price_quote

Kind = Literal["match", "registry", "text_flag", "price", "verdict"]


class TraceStep(BaseModel):
    kind: Kind
    title_ru: str
    title_kk: str
    detail: dict = Field(default_factory=dict)
    evidence_ref: Optional[int] = None      # index into Prediction.evidence


Trace = list[TraceStep]

STATUS_RU = {"building": "строится", "problem": "проблемный объект", "completed": "дом введён в эксплуатацию",
             "unknown": "статус неизвестен"}
STATUS_KK = {"building": "салынып жатыр", "problem": "проблемалы нысан", "completed": "үй пайдалануға берілген",
             "unknown": "мәртебесі белгісіз"}
BASIS_RU = {"permit": "основание — разрешение на привлечение денег дольщиков",
            "guarantee": "основание — гарантия Единого оператора", "confirmed_absent": "основание отсутствует",
            "unknown": "основание неизвестно"}
BASIS_KK = {"permit": "негізі — үлескерлердің ақшасын тартуға рұқсат",
            "guarantee": "негізі — Бірыңғай оператордың кепілдігі", "confirmed_absent": "негіз жоқ",
            "unknown": "негізі белгісіз"}
FLAG_RU = {"preliminary_contract": "предварительный договор", "early_booking": "платная бронь",
           "direct_installment": "рассрочка застройщику до ввода дома", "share_scheme": "долевая / паевая схема вне ДДУ"}
FLAG_KK = {"preliminary_contract": "алдын ала шарт", "early_booking": "ақылы бронь",
           "direct_installment": "үй берілгенге дейін құрылыс салушыға бөліп төлеу",
           "share_scheme": "ҮҚШ-дан тыс үлестік / пайлық схема"}
RISK_RU = {"red": "высокий риск", "yellow": "нужна проверка", "green": "основание подтверждено",
           "insufficient_data": "недостаточно данных",
           "not_applicable": "дом введён, проверка долевого строительства неприменима"}
RISK_KK = {"red": "жоғары тәуекел", "yellow": "тексеру қажет", "green": "негіз расталды",
           "insufficient_data": "деректер жеткіліксіз",
           "not_applicable": "үй пайдалануға берілген, үлестік құрылысты тексеру қолданылмайды"}


def _d(x: Optional[dt.date]) -> str:
    return x.strftime("%d.%m.%Y") if x else "—"


def _money(v) -> str:
    return f"{float(v):,.0f}".replace(",", " ")


def _keys(keys: dict) -> str:
    return ", ".join(f"{k}: {v}" for k, v in keys.items()) or "—"


def _step(kind, ru, kk, detail=None, ref=None) -> TraceStep:
    return TraceStep(kind=kind, title_ru=ru, title_kk=kk, detail=detail or {}, evidence_ref=ref)


def build_trace(pred: Prediction, st, ctx) -> Trace:
    evs = pred.to_json_dict()["evidence"]

    def ref(flag: str, typ: str) -> Optional[int]:
        return next((i for i, e in enumerate(evs) if e["flag"] == flag and e["type"] == typ), None)

    reg, m, row = ctx.registry, st.match, st.row
    steps: Trace = []

    # 1. match ---------------------------------------------------------------------------------
    if pred.match_status == "matched":
        cid = pred.complex_id
        cx = reg.complexes.get(cid)
        label = cx.label if cx else cid
        ru, kk = f"Нашёл в реестре: {label} ({cid})", f"Тізілімнен табылды: {label} ({cid})"
        if m.building_missing:
            ru += " — номер корпуса в объявлении не указан"
            kk += " — хабарландыруда корпус нөмірі көрсетілмеген"
        steps.append(_step("match", ru, kk, {"complex_id": cid, "label": label, "confidence": pred.match_confidence,
                                             "via": list(m.via), "keys": m.lookup_keys()}))
    elif pred.match_status == "not_found":
        snap = reg.snapshot_date()
        tail_ru = f" (реестр: последняя запись от {_d(snap)})" if snap else ""
        tail_kk = f" (тізілім: соңғы жазба {_d(snap)})" if snap else ""
        keys = m.lookup_keys()
        steps.append(_step("match", f"В реестре нет объекта по ключам: {_keys(keys)}{tail_ru}",
                           f"Тізілімде мына кілттер бойынша нысан жоқ: {_keys(keys)}{tail_kk}",
                           {"keys": keys, "registry_snapshot": snap.isoformat() if snap else None},
                           ref("unknown_object", "lookup")))
    elif len(m.candidates) == 1 and m.building_missing:
        c = m.candidates[0]
        label = f"{reg.complexes[c].label} ({c})" if c in reg.complexes else c
        steps.append(_step("match", f"Подходит один корпус: {label}, но в объявлении нет ни номера корпуса, ни адреса "
                                    "с домом — привязка к корпусу не подтверждена, нужен номер корпуса",
                           f"Бір корпус сәйкес келеді: {label}, бірақ хабарландыруда корпус нөмірі де, үй нөмірі бар "
                           "мекенжай да жоқ — корпусқа байланыс расталмаған, корпус нөмірі қажет",
                           {"candidates": list(m.candidates), "keys": m.lookup_keys()}))
    elif len(m.candidates) > 1:
        labels = [f"{reg.complexes[c].label} ({c})" if c in reg.complexes else c for c in m.candidates]
        steps.append(_step("match", "Подходят несколько корпусов: " + "; ".join(labels) + " — нужен номер корпуса",
                           "Бірнеше корпус сәйкес келеді: " + "; ".join(labels) + " — корпус нөмірі қажет",
                           {"candidates": list(m.candidates), "keys": m.lookup_keys()}))
    else:
        miss_ru, miss_kk = [], []
        if not (m.keys.names or m.name_hit):
            miss_ru.append("названия ЖК")
            miss_kk.append("ТҮК атауы")
        if not m.keys.full_address:
            miss_ru.append("адреса с номером дома")
            miss_kk.append("үй нөмірі бар мекенжай")
        steps.append(_step("match", "Для поиска в реестре не хватает: " + (", ".join(miss_ru) or "реквизитов корпуса"),
                           "Тізілімнен іздеуге жетпейді: " + (", ".join(miss_kk) or "корпус деректемелері"),
                           {"keys": m.lookup_keys()}))

    # 2. registry ------------------------------------------------------------------------------
    if pred.match_status == "matched":
        cid = pred.complex_id
        if row is None:
            steps.append(_step("registry", f"В реестре нет действующей записи по {cid} на {_d(st.date)}",
                               f"{_d(st.date)} күнге {cid} бойынша тізілімде қолданыстағы жазба жоқ",
                               {"complex_id": cid, "date": st.date.isoformat()}))
        else:
            src = row.source_ref or "—"
            if row.developer:
                b_ru = f", БИН {row.developer_bin}" if row.developer_bin else ""
                b_kk = f", БСН {row.developer_bin}" if row.developer_bin else ""
                steps.append(_step("registry", f"Застройщик по реестру: {row.developer}{b_ru} ({src})",
                                   f"Тізілім бойынша құрылыс салушы: {row.developer}{b_kk} ({src})",
                                   {"developer": row.developer, "developer_bin": row.developer_bin or None,
                                    "source_ref": row.source_ref or None},
                                   ref("developer_mismatch", "registry")))
            if st.scope == "completed":
                ru = f"Реестр на {_d(st.date)}: {STATUS_RU['completed']} ({src})"
                kk = f"{_d(st.date)} күнгі тізілім: {STATUS_KK['completed']} ({src})"
                r = ref("completed", "registry")
            else:
                ru = (f"Реестр на {_d(st.date)}: {STATUS_RU.get(st.construction_status)}, "
                      f"{BASIS_RU.get(st.basis_status)} ({src})")
                kk = (f"{_d(st.date)} күнгі тізілім: {STATUS_KK.get(st.construction_status)}, "
                      f"{BASIS_KK.get(st.basis_status)} ({src})")
                r = ref("no_permit", "registry")
            steps.append(_step("registry", ru, kk, {
                "complex_id": cid, "construction_status": st.construction_status, "basis_status": st.basis_status,
                "source_ref": row.source_ref or None, "document_ref": row.document_ref or None,
                "valid_from": row.valid_from.isoformat() if row.valid_from else None,
                "valid_to": row.valid_to.isoformat() if row.valid_to else None}, r))

    # 3. text flags ----------------------------------------------------------------------------
    any_scheme = False
    for i, e in enumerate(evs):
        if e["type"] != "text":
            continue
        q, fl = e["quote"], e["flag"]
        if fl in SCHEMES:
            any_scheme = True
            ru, kk = f"В тексте: «{q}» — {FLAG_RU[fl]}", f"Мәтінде: «{q}» — {FLAG_KK[fl]}"
            if st.scope == "completed":
                ru += " (дом введён — на уровень риска не влияет)"
                kk += " (үй берілген — тәуекел деңгейіне әсер етпейді)"
        else:  # developer_mismatch
            ru = f"В тексте назван застройщик: «{q}» — не совпадает с реестром"
            kk = f"Мәтінде құрылыс салушы аталған: «{q}» — тізіліммен сәйкес келмейді"
        steps.append(_step("text_flag", ru, kk, {"flag": fl, "quote": q}, i))
    if not any_scheme:
        steps.append(_step("text_flag",
                           "Схем оплаты (платная бронь, предварительный договор, рассрочка застройщику, "
                           "долевая схема) в тексте не найдено",
                           "Мәтінде төлем схемалары (ақылы бронь, алдын ала шарт, құрылыс салушыға бөліп төлеу, "
                           "үлестік схема) табылмады", {"flags": []}))

    # 4. price ---------------------------------------------------------------------------------
    lst = st.listing
    price, area, district = getattr(lst, "price_kzt", None), getattr(lst, "area_m2", None), \
        getattr(lst, "district_id", None)
    pk, a = st.price_kind, st.anomaly
    if a is not None:
        steps.append(_step("price",
                           f"Цена за м²: {_money(a.price_per_m2)} ₸ — ниже 75% медианы района "
                           f"{_money(a.median_kzt_m2)} ₸ ({a.district_id}, {a.month})",
                           f"1 м² бағасы: {_money(a.price_per_m2)} ₸ — аудан медианасының 75%-ынан төмен "
                           f"({_money(a.median_kzt_m2)} ₸, {a.district_id}, {a.month})",
                           {"price_kzt": a.price_kzt, "area_m2": a.area_m2, "price_per_m2": round(a.price_per_m2, 2),
                            "median_kzt_m2": a.median_kzt_m2, "district_id": a.district_id, "month": a.month},
                           ref("price_anomaly", "calculation")))
    elif pk == "full":
        month = st.date.strftime("%Y-%m")
        med = ctx.prices.median(district, month) if area and area > 0 else None
        if med is not None:
            ppm = Decimal(repr(price)) / Decimal(repr(area))
            share = ppm / Decimal(repr(med.median_kzt_m2)) * 100
            steps.append(_step("price",
                               f"Цена за м²: {_money(ppm)} ₸ — {share:.0f}% медианы района {_money(med.median_kzt_m2)} ₸ "
                               f"({district}, {month}), не ниже 75%",
                               f"1 м² бағасы: {_money(ppm)} ₸ — аудан медианасының {share:.0f}%-ы "
                               f"({_money(med.median_kzt_m2)} ₸, {district}, {month}), 75%-дан төмен емес",
                               {"price_kzt": price, "area_m2": area, "price_per_m2": round(float(ppm), 2),
                                "median_kzt_m2": med.median_kzt_m2, "district_id": district, "month": month}))
        else:
            steps.append(_step("price", "Полная цена указана, но нет площади или медианы по району — "
                                        "сравнение с рынком не проводилось",
                               "Толық баға көрсетілген, бірақ аудан не аймақ медианасы жоқ — нарықпен салыстырылмады",
                               {"price_kzt": price, "area_m2": area, "district_id": district}))
    elif pk in ("deposit", "monthly"):
        q = price_quote(st.text, price, pk)
        what_ru = "первый взнос" if pk == "deposit" else "ежемесячный платёж"
        what_kk = "бастапқы жарна" if pk == "deposit" else "ай сайынғы төлем"
        if q:
            steps.append(_step("price", f"Сумма {_money(price)} ₸ — {what_ru}, а не полная цена: «{q}»",
                               f"{_money(price)} ₸ сомасы — {what_kk}, толық баға емес: «{q}»",
                               {"price_kzt": price, "price_kind": pk, "quote": q}))
        else:
            steps.append(_step("price", "Полная цена квартиры не указана — сравнение с рынком не проводилось",
                               "Пәтердің толық бағасы көрсетілмеген — нарықпен салыстырылмады",
                               {"price_kzt": price, "price_kind": pk}))
    elif price:
        steps.append(_step("price", "Не удалось понять, полная ли это цена квартиры — сравнение с рынком не проводилось",
                           "Бұл пәтердің толық бағасы ма, анықталмады — нарықпен салыстырылмады",
                           {"price_kzt": price, "price_kind": pk}))

    # 5. verdict -------------------------------------------------------------------------------
    steps.append(_step("verdict", f"Итог: {RISK_RU[pred.risk]}", f"Қорытынды: {RISK_KK[pred.risk]}",
                       {"risk": pred.risk, "flags": list(pred.flags)}))
    return steps


def fallback_trace(pred: Prediction) -> Trace:
    return [_step("verdict", f"Итог: {RISK_RU[pred.risk]} (автоматическая проверка не удалась)",
                  f"Қорытынды: {RISK_KK[pred.risk]} (автоматты тексеру сәтсіз аяқталды)",
                  {"risk": pred.risk, "flags": list(pred.flags)})]


def trace_quotes(trace: Trace) -> list[str]:
    return [s.detail["quote"] for s in trace if s.detail.get("quote")]
